# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet's checks, each fatal (ADR-0029 decision 4 as amended; design-v8.7 §10 Part sheets, The four fatal
checks and Reconciliation; ported from ``research/drawing-layer/drawing_layer/checks.py``). They read the painted
primitives, never the layout's intentions: a placed record says only which annotation is expected and where its
features are, and the painted list decides whether it is there and attached.

- **The overlap lint**: text and frames over each other, over view geometry or a detail's circle, crossed by an
  annotation line or under a section's filled arrowhead or solid fill; two detail circles that cross; a dimension
  line across a view or a detail's circle; anything outside the frame or on the title block; views closer than 5 mm.
- **The extension lines**: a 1 mm gap, a 2 mm overshoot, square, across the painted dimension line, off the outline.
- **The frame attachment**: a frame on a feature of size beneath that feature's size dimension and on its shoulder,
  or, beneath a detail's diameter, under its dimension line where its extension lines end, with no leader of its own; a frame on a surface on its own leader to the surface's edge, and a runout frame on its
  own one leader whose arrow ends on its feature's own rim.
- **The title block**: no placeholder, no claim of approval, a scale every view is drawn at, every value in its cell.
- **The section checks** (``sectioncheck``): ``section.no_material``, ``section.hatch`` and ``section.plane_marked``
  on each section view's cut faces and painted marks; the four checks above read the section's primitives too.
- **Reconciliation [C-21]**: each ``[drawing]`` dimension painted on its own features with its value, its
  dimension line and its two arrows on its extension lines, its basic box when it is basic, and for a diameter or
  radius a leader that ends with its arrow where a view draws the feature's circle and sees the feature's own rim at
  that tip (not another feature's rim on the same circle) and a shoulder under its value, or for a diameter drawn
  across the outline in a section its two extension lines leaving its feature's own wall there, one on each side of
  the axis (``View.walls``), never a coaxial bore's; a radius with ``count``
  reads its number of features, as 2x R3, and a radius with ``centre`` has each coordinate of its arc's centre from
  its datum's plane painted as a dimension of its own;
  each tolerance frame with its characteristic's symbol, its zone and its datums, every compartment stroke for
  stroke, on its feature (a runout frame's own leader ending, under its arrow, on the feature's own rim); each datum
  indicator on its plane (in a section, on a segment of the plane's own trace), or for an axis datum on exactly one
  painted diameter, its own feature's: hanging from its shoulder, or, across the outline in a section, its base on
  one extension line where the dimension line meets it and its apex beyond that end, in line with the dimension line
  (ISO 5459), with its stem to its frame; the centre lines of each
  feature of size; the general texture, its symbol stroke for stroke, the notes, the edges' indication, and the title
  block's values as the request and the record give them. One left out, dropped or moved is
  ``drawing.characteristic_missing``. The marks whose strokes the sheet derives (a frame's compartments, a centre
  line, the texture symbol) are drawn again from the painted frame's corner, the view or the sheet's frame, and the
  painted list must hold each stroke."""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from typing import Any

from benchhand_kernel.drawing import detail, detail_checks, lint, reference
from benchhand_kernel.drawing.annotations import (
    FLAG_REACH_MM,
    PROFILE,
    RUNOUT,
    Datum,
    Dimension,
    EdgeFlag,
    NoteFlag,
    ProfileFrame,
    ToleranceFrame,
    centre_id,
    centred,
    flag_number,
    measured_features,
    requested_datums,
    requested_frame,
    stated_tolerance,
)
from benchhand_kernel.drawing.detail import DetailView, holds
from benchhand_kernel.drawing.edgenote import EDGE_NOTE_OWNER, noted_faces
from benchhand_kernel.drawing.extension import (
    EXTENSION_GAP_MM,
    EXTENSION_TOLERANCE_MM,
    ON_GEOMETRY_MM,
    centre_owner,
    extension_findings,
    from_arc_centre,
    leader_findings,
    leader_tip,
    leaders,
    on_drawn_circle,
    on_view,
)
from benchhand_kernel.drawing.findings import CHARACTERISTIC_MISSING, DrawingRefused, Finding
from benchhand_kernel.drawing.fits import TEXTURE_OPEN_NOTE
from benchhand_kernel.drawing.frame import feature_of
from benchhand_kernel.drawing.general import MODEL_NOTE, is_model_note
from benchhand_kernel.drawing.geometry import (
    JOIN_GAP_MM,
    Box,
    Point,
    Segment,
    distance_to_line,
    distance_to_segment,
    runs,
    segment_hits_box,
)
from benchhand_kernel.drawing.intent import noted
from benchhand_kernel.drawing.layout import (
    BASIC_PAD_MM,
    CENTRE_OVERSHOOT_MM,
    DOT_MM,
    FRAME_HEIGHT_MM,
    OUTWARD,
    along_view,
    axis_length,
    centre_lines,
    edge_on,
    keeps_axis,
    length_walls,
    on_own_rim,
    plane_edge,
    sees_rim,
    symbol,
    tolerance_frame,
    wall_sides,
)
from benchhand_kernel.drawing.marks import texture_corner, texture_symbol
from benchhand_kernel.drawing.pages import page_of
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import (
    FeaturePoint,
    Line,
    PlacedDimension,
    PlacedFrame,
    Polygon,
    Primitive,
    Rect,
    Text,
)
from benchhand_kernel.drawing.profile import PROFILE_NOTE, profile_tolerances, record_frame, surface_parts
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature
from benchhand_kernel.drawing.sectioncheck import check_sections
from benchhand_kernel.drawing.sheet import Page, Sheet, item
from benchhand_kernel.drawing.titleblock import check_title_block

FRAME_STACK_GAP_MM = 1.0  # a frame goes directly beneath the size dimension's value
VIEW_CLEARANCE_MM = 5.0


def _area_findings(sheet: Sheet) -> list[Finding]:
    """Each annotation inside its sheet's frame and off its title block, each view inside its sheet's drawing area,
    and no two views closer than 5 mm; a sheet's is the one whose part of the layout plane holds it (``pages``)."""
    findings = []
    every = {page.number: page for page in sheet.every_page}
    for p in sheet.annotations:
        page = every.get(page_of(p.box))
        if (
            page is None
            or not page.frame.shrunk(5.0).contains(p.box)
            or p.box.shrunk().overlaps(page.title_block)
        ):
            findings.append(
                Finding("sheet.outside", f"{lint.name(p)} is outside the drawing frame or on the title block")
            )
    views = sheet.drawn_views
    for index, view in enumerate(views):
        page = every.get(view.plan.sheet)
        if page is None or not page.drawing_area.contains(view.box):
            findings.append(Finding("sheet.outside", f"view {view.plan.id} is outside the drawing area"))
        for other in views[index + 1 :]:
            if view.box.grown(VIEW_CLEARANCE_MM).overlaps(other.box):
                message = f"views {view.plan.id} and {other.plan.id} are closer than 5 mm"
                findings.append(Finding("overlap.view", message))
    return findings


def lint_overlaps(sheet: Sheet) -> list[Finding]:
    """Text and frames over each other, over view geometry or over any annotation line; dimension lines across the
    geometry; anything outside the frame or on the title block; views on one another."""
    crossing, solids, fills = (
        lint.lines(sheet.annotations),
        lint.solids(sheet.annotations),
        lint.fills(sheet.annotations),
    )
    circles = detail.circle_strokes(sheet.annotations)  # a detail's circle is painted like a view's edges
    findings = lint.box_findings(solids, lint.strokes(sheet.drawn_views) + circles, crossing)
    findings += [f for solid in solids for f in lint.filled_findings(solid, fills)]
    geometry = [s for view in sheet.drawn_views for s in (*view.visible, *view.hidden)]
    geometry += [s for s, _ in circles]
    findings += [
        Finding("overlap.annotation", f"the detail circle of {later} crosses the detail circle of {earlier}")
        for later, earlier in detail.crossings(sheet.annotations)
    ]
    return findings + lint.dimension_line_findings(crossing, geometry) + _area_findings(sheet)


def check_extension_lines(sheet: Sheet) -> list[Finding]:
    """Each linear dimension's painted extension lines against its painted dimension line (spike bhn-x2k3s,
    defect b)."""
    drawn = {view.plan.id: view for view in sheet.drawn_views}  # a section view holds a linear dimension too
    return [f for d in sheet.dimensions for f in extension_findings(d, drawn[d.view], sheet.annotations)]


def _painted_frame(painted: Sequence[Primitive], frame_id: str) -> Box | None:
    return next(
        (p.box for p in painted if isinstance(p, Rect) and p.role == "frame" and p.owner == frame_id), None
    )


def _value_box(painted: Sequence[Primitive], owner: str) -> Box | None:
    return next(
        (p.box for p in painted if isinstance(p, Text) and p.role == "value" and p.owner == owner), None
    )


def _shoulder_beneath(painted: Sequence[Primitive], size_id: str, frame: Box) -> bool:
    """A painted horizontal leader of the size dimension, below the frame and as wide as it."""
    return any(
        abs(s.a.y - s.b.y) <= ON_GEOMETRY_MM
        and s.a.y >= frame.y1
        and min(s.a.x, s.b.x) <= frame.x0
        and max(s.a.x, s.b.x) >= frame.x1
        for s in leaders(painted, size_id)
    )


def _own_leader_findings(sheet: Sheet, frame: PlacedFrame) -> list[Finding]:
    """A frame with its own leader: on a plane, to the surface's edge; on an axis feature, as a runout frame is, one
    leader whose arrow ends on the feature's own rim in a view along its axis."""
    feature = sheet.features[frame.feature]
    if not isinstance(feature, AxisFeature):
        return leader_findings(frame, sheet.views[frame.view], sheet.annotations)
    name = f"tolerance {frame.id}"
    if frame.attached_to is not None or len(leaders(sheet.annotations, frame.id)) != 1:
        return [Finding("frame.leader", f"{name}: a frame on a surface needs its own leader to the surface")]
    if not _leader_reaches(sheet, frame.id, feature):
        return [Finding("frame.leader_target", f"{name}: the leader does not end on {feature.id}'s rim")]
    if not _joined_runout_leader(sheet, frame.id, feature):
        message = f"{name}: the leader does not join the frame to {feature.id}'s rim"
        return [Finding("frame.leader_target", message)]
    return []


def _size_frame_findings(
    frame: PlacedFrame,
    size: PlacedDimension | None,
    painted: Sequence[Primitive],
    stack_top: float,
    in_detail: bool = False,
) -> list[Finding]:
    name = f"tolerance {frame.id}"
    box = _painted_frame(painted, frame.id)
    value = _value_box(painted, size.id) if size else None
    if (
        size is None
        or size.operation != "diameter"
        or size.features != (frame.feature,)
        or not (box and value)
    ):
        message = f"{name}: a frame on a feature of size goes with that feature's size dimension"
        return [Finding("frame.detached", message)]
    findings = []
    if not 0 <= box.y0 - stack_top <= FRAME_STACK_GAP_MM or abs(box.x0 - value.x0) > 0.5:
        findings.append(
            Finding("frame.detached", f"{name}: the frame is not directly beneath {size.id}'s value")
        )
    if in_detail and not detail_checks.under_dimension_line(painted, size.id, box):
        message = f"{name}: {size.id}'s dimension line does not run above the frame"
        findings.append(Finding("frame.detached", message))
    elif not in_detail and not _shoulder_beneath(painted, size.id, box):
        findings.append(
            Finding("frame.detached", f"{name}: {size.id}'s leader does not run beneath the frame")
        )
    if leaders(painted, frame.id):
        message = f"{name}: the frame has its own leader; ISO 1101 joins it to {size.id}"
        findings.append(Finding("frame.leader", message))
    return findings


def check_frame_attachment(sheet: Sheet) -> list[Finding]:
    """ISO 1101: a frame on a feature of size sits beneath that feature's size dimension; a frame on a surface ends
    its leader on the surface's outline, never inside a hole (spike bhn-x2k3s, defect d)."""
    dimensions = {d.id: d for d in sheet.dimensions}
    painted = sheet.annotations
    boxes = {f.id: _painted_frame(painted, f.id) for f in sheet.frames}
    findings: list[Finding] = []
    stacks: dict[str, float] = {}
    for frame in sorted(sheet.frames, key=lambda f: (f.attached_to or "", (boxes[f.id] or f.box).y0)):
        if not frame.of_size:
            findings += _own_leader_findings(sheet, frame)
            continue
        key = frame.attached_to or ""
        size = dimensions.get(key)
        in_detail = size is not None and isinstance(sheet.views.get(size.view), DetailView)
        value = _value_box(painted, key)
        start = detail_checks.frame_stack_top(painted, key) if in_detail else (value.y1 if value else 0.0)
        top = stacks.get(key, start)
        findings += _size_frame_findings(frame, size, painted, top, in_detail)
        stacks[key] = (boxes[frame.id] or frame.box).y1
    return findings


def _scale_findings(sheet: Sheet, text: str) -> list[Finding]:
    """The painted scale ``n:d`` must be the factor every view but a detail view is drawn at, which the detail's own
    label states (``detail_checks``); anything else is a false pass."""
    numerator, _, denominator = text.partition(":")
    if not (numerator.isdigit() and denominator.isdigit() and int(denominator) > 0):
        return [Finding("title.scale", f"scale {text!r} is not of the form n:d")]
    stated = int(numerator) / int(denominator)
    return [
        Finding("title.scale", f"scale {text} but view {view_id} is drawn at {view.scale:g}")
        for view_id, view in ((v.plan.id, v) for v in sheet.drawn_views)
        if not isinstance(view, DetailView) and abs(view.scale - stated) > 1e-9 * stated
    ]


def title_lines(sheet: Sheet | Page) -> dict[str, list[Text]]:
    """The painted title block value texts of a sheet (``sheet``, or one ``Page`` of a drawing of several) by their
    field's key, a wrapped value's lines top first."""
    lines: dict[str, list[Text]] = {}
    for p in sheet.furniture:
        if isinstance(p, Text) and p.role == "value":
            lines.setdefault(p.owner, []).append(p)
    return lines


def title_values(sheet: Sheet | Page) -> dict[str, str]:
    """The painted title block values by their field's key: a wrapped value's lines joined by the one space the
    wrap took out (``cellfit``)."""
    return {key: " ".join(t.text for t in texts) for key, texts in title_lines(sheet).items()}


def check_title(sheet: Sheet) -> list[Finding]:
    """On each sheet's title block: no placeholder, no claim of approval, a scale every view is drawn at, and every
    line of every value inside its cell, read from the painted title block texts."""
    findings: list[Finding] = []
    for page in sheet.every_page:
        lines = title_lines(page)
        values = title_values(page)
        keys = [f.key for f in page.fields]
        here = check_title_block(values, keys, sheet.date)
        here += _scale_findings(sheet, values.get("scale", ""))
        for cell in page.cells:
            inside = cell.box.shrunk(0.5)
            if any(not inside.contains(text.box) for text in lines.get(cell.key, ())):
                here.append(Finding("title.overflow", f"{cell.key} does not fit its cell"))
        where = "" if sheet.count == 1 else f"sheet {page.number}: "
        findings += [Finding(f.code, where + f.message) for f in here]
    return findings


# --- reconciliation [C-21] ----------------------------------------------------------------------------------------


def _owned(painted: Sequence[Primitive], owner: str, kind: type, role: str) -> list:
    return [p for p in painted if isinstance(p, kind) and p.role == role and p.owner == owner]


def _plane_segments(view: View, feature: PlaneFeature) -> list[Segment]:
    """The plane's own edge in ``view``: in a section, the segments of its own trace, not the span across them."""
    trace = view.trace(feature.id)
    if trace is not None:
        return list(trace)
    points = sorted(plane_edge(view, feature), key=lambda p: (p.x, p.y))
    return [Segment(points[0], points[-1])] if points else []


def _leaves(
    extension: Segment, view: View, feature: Feature, painted: Sequence[Primitive], arc: bool
) -> bool:
    """Whether ``extension`` leaves ``feature``, as seen in ``view``, with its gap: an axis's full circle the view
    draws, or the centre mark of an arc the view draws as an arc (``from_arc_centre``). With ``arc``, the centre of
    an arc that a radius locates, only the arc's own drawn rim and its centre mark attach it, even where a full
    circle of another feature lies on its circle."""
    start = extension.a
    if isinstance(feature, AxisFeature):
        if not along_view(view, feature):
            return False
        centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
        if abs((start - centre).length() - radius - EXTENSION_GAP_MM) > EXTENSION_TOLERANCE_MM:
            return False
        fp = FeaturePoint(centre, radius, feature.id, arc)
        if not arc and on_view(centre, radius, view):
            return True
        return from_arc_centre(extension, fp, view, painted)
    if not edge_on(view, feature):
        return False
    gap = min((distance_to_segment(start, s) for s in _plane_segments(view, feature)), default=float("inf"))
    return abs(gap - EXTENSION_GAP_MM) <= EXTENSION_TOLERANCE_MM


def _leader_reaches(sheet: Sheet, owner: str, feature: Feature) -> bool:
    """Whether the owner's painted leader ends, under its arrow, where a view along the axis draws the feature's own
    rim at that tip: another feature's rim on the same circle, where the view doesn't see the feature's own, is not
    it, though the view sees the feature's rim elsewhere on the circle."""
    if not isinstance(feature, AxisFeature):
        return False
    arrows = _owned(sheet.annotations, owner, Polygon, "arrow")
    for view in sheet.views.values():
        if not sees_rim(view, feature):
            continue
        centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
        tip = leader_tip(sheet.annotations, owner, centre, radius, view)
        if tip is None or not on_own_rim(view, feature, tip):
            continue
        if any((arrow.points[0] - tip).length() <= ON_GEOMETRY_MM for arrow in arrows):
            return True
    return False


def _joined_runout_leader(sheet: Sheet, owner: str, feature: Feature) -> bool:
    """Whether the owner's one painted leader joins its painted frame, at one end, to the feature's own rim, at the
    other, where its arrow stands: the frame, the leader and the arrow on the proven rim are one connected mark. A
    leader that ends on the rim but starts off the frame, or starts on the frame and ends off the rim, joins nothing.
    The attachment check and the reconciliation both ask it."""
    box = _painted_frame(sheet.annotations, owner)
    if box is None or not isinstance(feature, AxisFeature):
        return False
    arrows = _owned(sheet.annotations, owner, Polygon, "arrow")
    for view in sheet.views.values():
        if not sees_rim(view, feature):
            continue
        centre, radius = view.to_sheet(feature.point), feature.radius * view.scale
        for segment in leaders(sheet.annotations, owner):
            for tip, tail in ((segment.a, segment.b), (segment.b, segment.a)):
                if (
                    abs((tip - centre).length() - radius) <= ON_GEOMETRY_MM
                    and on_drawn_circle(tip, centre, radius, view)
                    and on_own_rim(view, feature, tip)
                    and _on_outline(tail, box)
                    and any((arrow.points[0] - tip).length() <= ON_GEOMETRY_MM for arrow in arrows)
                ):
                    return True
    return False


def _on_its_features(sheet: Sheet, owner: str, features: Sequence[str], measured: Dimension) -> bool:
    """Whether the dimension's painted lines reach each of its own features in one view: an extension line leaving
    each, or for a diameter or radius a leader that ends on the feature's drawn circle, or for a detail's diameter
    the extension lines at the two ends of the circle in its detail view. A coordinate of a radius's arc centre
    leaves the arc only by its own drawn rim and centre mark (``_leaves``)."""
    if measured.detail is not None:
        return detail_checks.diameter_reaches(sheet, owner, measured.detail, features[0])
    if measured.operation in {"diameter", "radius"}:
        return _leader_reaches(sheet, owner, sheet.features[features[0]])
    extensions = [line.segment for line in _owned(sheet.annotations, owner, Line, "extension")]
    return any(
        all(
            any(
                _leaves(extension, view, sheet.features[name], sheet.annotations, name == measured.arc)
                for extension in extensions
            )
            for name in features
        )
        for view in sheet.drawn_views
    )


def _drawn_as_dimension(sheet: Sheet, owner: str, operation: str) -> str | None:
    """What a linear dimension's painted list lacks: its one dimension line or its two arrows."""
    if operation in {"diameter", "radius"}:
        return None
    if len(_owned(sheet.annotations, owner, Line, "dimension")) != 1:
        return "no dimension line"
    arrows = _owned(sheet.annotations, owner, Polygon, "arrow")
    if len(arrows) != 2:
        return "not two arrows"
    if not _arrows_on_extensions(sheet, owner, arrows):
        return "its arrows off its extension lines"
    return None


def _from_start(tip: Point, extension: Segment) -> bool:
    """Whether ``tip`` lies on the extension's line at or past its start: on the painted run, or past its end, which
    the overshoot refuses."""
    u = (extension.b - extension.a).unit()
    reach = (tip.x - extension.a.x) * u.x + (tip.y - extension.a.y) * u.y
    return distance_to_line(tip, extension) <= ON_GEOMETRY_MM and reach >= -ON_GEOMETRY_MM


def _arrows_on_extensions(sheet: Sheet, owner: str, arrows: Sequence[Polygon]) -> bool:
    """Whether each arrow is a filled triangle of nonzero area (``_spans_area``) whose tip is on the painted dimension
    line where it meets a painted extension line, never before that line's start, where the marks would leave a gap,
    the two tips apart and on two different extension lines. How far each extension line runs is the extension
    check's."""
    level = _owned(sheet.annotations, owner, Line, "dimension")[0].segment
    extensions = [line.segment for line in _owned(sheet.annotations, owner, Line, "extension")]
    met = []
    for arrow in arrows:
        tip = arrow.points[0]
        if not arrow.filled or len(arrow.points) != 3 or not _spans_area(tuple(arrow.points)):
            return False
        if distance_to_segment(tip, level) > ON_GEOMETRY_MM:
            return False
        met.append({i for i, s in enumerate(extensions) if s.length() > 0 and _from_start(tip, s)})
    tips_apart = (arrows[0].points[0] - arrows[1].points[0]).length() > ON_GEOMETRY_MM
    return tips_apart and all(met) and len(met[0] | met[1]) >= 2


def _shouldered(sheet: Sheet, owner: str, value: Text) -> bool:
    """Whether a leader dimension's leader turns into a horizontal shoulder at its knee, running under its value."""
    own = leaders(sheet.annotations, owner)
    return any(
        (shoulder.a - leader.b).length() <= ON_GEOMETRY_MM
        and abs(shoulder.a.y - shoulder.b.y) <= ON_GEOMETRY_MM
        and shoulder.a.y >= value.box.y1
        and min(shoulder.a.x, shoulder.b.x) <= value.box.x0
        and max(shoulder.a.x, shoulder.b.x) >= value.box.x1
        for leader in own
        for shoulder in own
        if shoulder is not leader
    )


def _boxed(sheet: Sheet, owner: str, value: Text) -> bool:
    """Whether a basic dimension's value is painted in its box, which is drawn close round it."""
    tight = value.box.grown(BASIC_PAD_MM + ON_GEOMETRY_MM)
    return any(
        rect.box.contains(value.box) and tight.contains(rect.box)
        for rect in _owned(sheet.annotations, owner, Rect, "basic")
    )


def _painted_across(sheet: Sheet, owner: str, measured: Dimension) -> bool:
    """Whether an ordinary view's diameter is painted across an outline, with a dimension line and no leader, as a
    section draws it: then it is held to its feature's own wall in a section (``_across_reaches``)."""
    return (
        measured.operation == "diameter"
        and measured.detail is None
        and bool(_owned(sheet.annotations, owner, Line, "dimension"))
        and not leaders(sheet.annotations, owner)
    )


def _leaves_wall(extension: Segment, side: Sequence[Segment]) -> bool:
    """Whether ``extension`` leaves one side of the feature's own wall: it lies on the line of one of the side's
    segments and starts the extension gap beyond that segment's end, running away from it."""
    for segment in side:
        if segment.length() <= 0 or distance_to_line(extension.a, segment) > ON_GEOMETRY_MM:
            continue
        if distance_to_line(extension.b, segment) > ON_GEOMETRY_MM:
            continue
        gap = distance_to_segment(extension.a, segment)
        if (
            abs(gap - EXTENSION_GAP_MM) <= EXTENSION_TOLERANCE_MM
            and distance_to_segment(extension.b, segment) > gap
        ):
            return True
    return False


def _across_reaches(sheet: Sheet, owner: str, feature: Feature) -> bool:
    """Whether a diameter painted across the outline stands on its feature's own wall in one section: two painted
    extension lines, each leaving one side of the wall the section proves (``wall_sides``), the feature's own cylinder
    faces cut in the kept side, so no coaxial bore's wall stands for it."""
    if not isinstance(feature, AxisFeature):
        return False
    extensions = [line.segment for line in _owned(sheet.annotations, owner, Line, "extension")]
    if len(extensions) != 2:
        return False
    for section in sheet.sections:
        sides = wall_sides(section.view, feature)
        if sides is None:
            continue
        first, second = sides
        if any(
            _leaves_wall(a, first) and _leaves_wall(b, second)
            for a, b in (tuple(extensions), tuple(reversed(extensions)))
        ):
            return True
    return False


def _one_dimension(sheet: Sheet, request_id: str, features: Sequence[str], stated: str = "") -> str | None:
    measured = next((d for d in sheet.model.dimensions if d.id == request_id), None)
    if measured is None:
        return "the annotation model holds no such dimension"
    values = _owned(sheet.annotations, request_id, Text, "value")
    wrong = _value_findings(values, measured, stated)
    if wrong is not None:
        return wrong
    across = _painted_across(sheet, request_id, measured)
    drawn_as = (
        "distance" if measured.detail or across else measured.operation
    )  # a detail's diameter is drawn across
    lacking = _drawn_as_dimension(sheet, request_id, drawn_as)
    if lacking is not None:
        return f"the sheet paints {lacking} for {measured.text}"
    if measured.basic and not _boxed(sheet, request_id, values[0]):
        return f"the sheet paints its basic value {measured.text} without its box"
    leader = measured.operation in {"diameter", "radius"} and not measured.detail and not across
    if leader and not _shouldered(sheet, request_id, values[0]):
        return f"the sheet paints no shoulder under its value {measured.text}"
    if across and not _across_reaches(sheet, request_id, sheet.features[features[0]]):
        return f"its painted extension lines don't leave {features[0]}'s own wall in a section"
    return None if across else _reaches(sheet, request_id, features, measured)


def _value_findings(values: Sequence[Text], measured: Dimension, stated: str) -> str | None:
    """What the painted ``values`` lack: the model's one value, and after it the tolerance the record ``stated``."""
    if [t.text for t in values] != [measured.text]:
        texts = [t.text for t in values]
        return f"the sheet paints {texts or 'no value'}, not its value {measured.text}"
    if stated and not measured.text.endswith(f" {stated}"):
        return f"the sheet paints {measured.text} without its stated tolerance {stated}"
    return None


def _reaches(sheet: Sheet, request_id: str, features: Sequence[str], measured: Dimension) -> str | None:
    """What a dimension drawn on extension lines or a leader doesn't reach of its features, or None: a length of a
    bore or shaft the ends of its own wall in a section (``_length_reaches``), any other its features
    (``_on_its_features``)."""
    axis = axis_length(measured, sheet.features)
    if axis is not None:
        if not _length_reaches(sheet, request_id, axis):
            return f"its painted extension lines don't leave the ends of {axis.id}'s own wall in a section"
        return None
    if not _on_its_features(sheet, request_id, features, measured):
        return f"its painted lines don't reach {', '.join(features)}"
    return None


def _length_reaches(sheet: Sheet, owner: str, feature: AxisFeature) -> bool:
    """Whether a length of a bore or shaft stands on its own wall in one section: two painted extension lines, each
    leaving one end of one side of the feature's own wall there (``length_walls``), the extension gap beyond it, or
    beyond the far end of the outline that runs on from it, and running square to the axis, away from it, on the
    wall end's own line, the two on two different ends."""
    extensions = [line.segment for line in _owned(sheet.annotations, owner, Line, "extension")]
    for view in sheet.drawn_views:
        for side, walls, reach in length_walls(view, feature):
            outward = OUTWARD[side]
            met = [
                {i for i, e in enumerate(extensions) if _leaves_end(e, (wall, far), outward, view.scale)}
                for wall, far in zip(walls, reach, strict=True)
            ]
            if all(met) and len(met[0] | met[1]) >= 2:
                return True
    return False


def _leaves_end(extension: Segment, end: tuple[Point, Point], outward: Point, scale: float) -> bool:
    """Whether ``extension`` starts the extension gap along ``outward`` from where the wall end's extension line
    leaves, the end itself or the far end of the outline that runs on from it (``outline_reach``), both of ``end``,
    and runs that way on the wall end's own line, the line through the end itself along ``outward``. Both its ends
    lie on that line to model-space precision (``JOIN_GAP_MM`` times the view's ``scale``), as the placer paints it,
    not merely within the sampled edges' 0.01 mm: a line slid 0.008 mm sideways leaves no end of the wall (PR #1537
    delta review, P0). The outline may lie that precision off the line too, and the line is the wall end's, not the
    outline's far end's, so the precision is spent once: an outline 0.75 of it off and an extension line another 0.75
    of it beyond leave no end of the wall (PR #1537 delta review 2, P0)."""
    wall, far = end
    start = far + outward.scaled(EXTENSION_GAP_MM)
    run = extension.b - extension.a
    along = run.x * outward.x + run.y * outward.y
    line = Segment(wall, wall + outward)
    return (
        (extension.a - start).length() <= EXTENSION_TOLERANCE_MM
        and along > 0
        and all(distance_to_line(p, line) <= JOIN_GAP_MM * scale for p in (extension.a, extension.b))
    )


def _requested(sheet: Sheet) -> list[tuple[str, tuple[str, ...], str]]:
    """Each dimension the record asks for, by id with the features its painted lines must reach and the tolerance
    it states: every ``[drawing]`` dimension, measured between its features as ``measured_features`` gives them (a
    location from its origin plane, a thickness from a bore's floor), and for a radius with ``centre`` each
    coordinate of its arc's centre, from the datum's plane to the arc."""
    declared = {label: datum.feature for label, datum in (sheet.record.datum_features or {}).items()}
    requested = []
    for request in sheet.record.dimensions or ():
        try:
            features = measured_features(request, sheet.record, sheet.features)
            stated = stated_tolerance(request)
        except DrawingRefused:  # the annotation model refused it too, so it holds no such dimension
            features, stated = tuple(request.features), ""
        requested.append((request.id, features, stated))
        requested += [
            (centre_id(request.id, label), (declared[label], request.features[0]), "")
            for label in request.centre or ()
        ]
    return requested


def _dimension_findings(sheet: Sheet) -> list[Finding]:
    findings = []
    for request_id, features, stated in _requested(sheet):
        missing = _one_dimension(sheet, request_id, features, stated)
        if missing is not None:
            findings.append(Finding(CHARACTERISTIC_MISSING, f"dimension {request_id}: {missing}"))
    return findings


def _frame_texts(sheet: Sheet, owner: str, box: Box) -> list[str]:
    inside = [t for t in _owned(sheet.annotations, owner, Text, "value") if box.contains(t.box)]
    return [t.text for t in sorted(inside, key=lambda t: t.box.x0)]


def _symbol_painted(sheet: Sheet, owner: str, characteristic: str, box: Box) -> bool:
    """Whether the frame's first compartment holds its characteristic's painted symbol, stroke for stroke."""
    cell = Box(box.x0, box.y0, box.x0 + FRAME_HEIGHT_MM, box.y0 + FRAME_HEIGHT_MM)
    painted = [item(p) for p in sheet.annotations if p.role == "symbol" and p.owner == owner]
    expected = [item(p) for p in symbol(characteristic, cell, owner)]
    return sorted(map(repr, painted)) == sorted(map(repr, expected))


def _strokes(primitives: Sequence[Primitive]) -> list[str]:
    return sorted(repr(item(p)) for p in primitives)


def _compartments_painted(sheet: Sheet, frame: ToleranceFrame, box: Box) -> bool:
    """Whether the frame's outline, its compartment lines, its symbol and its texts are painted stroke for stroke as
    the frame is drawn from its painted corner."""
    _, expected = tolerance_frame(frame, Point(box.x0, box.y0))
    painted = [p for p in sheet.annotations if p.owner == frame.id and p.role in {"frame", "symbol", "value"}]
    return _strokes(painted) == _strokes(expected)


def _frame_on_size(sheet: Sheet, box: Box, placed: PlacedFrame) -> bool:
    """Whether a frame is placed with a diameter of its own feature and sits beneath that diameter's painted value.
    How far beneath, the frame-attachment check holds to the painted stack (``check_frame_attachment``)."""
    sizes = {d.id for d in sheet.dimensions if d.operation == "diameter" and d.features == (placed.feature,)}
    if not placed.of_size or placed.attached_to not in sizes:
        return False
    value = _value_box(sheet.annotations, placed.attached_to)
    return value is not None and abs(value.x0 - box.x0) <= 0.5 and value.y1 <= box.y0 + ON_GEOMETRY_MM


def _frame_on_surface(sheet: Sheet, owner: str, feature: PlaneFeature) -> bool:
    """Whether a frame's own leader ends on ``feature``'s edge in a view that shows it edge-on."""
    tips = [s.b for s in leaders(sheet.annotations, owner)]
    return any(
        edge_on(view, feature)
        and any(
            distance_to_segment(tip, s) <= ON_GEOMETRY_MM
            for tip in tips
            for s in _plane_segments(view, feature)
        )
        for view in sheet.views.values()
    )


def _frame_message(sheet: Sheet, frame: ToleranceFrame) -> str | None:
    """Why the record's frame isn't painted and placed once, as the record states it, on its own feature, or None."""
    box = _painted_frame(sheet.annotations, frame.id)
    expected = [frame.zone, *frame.datums]
    if box is None or _frame_texts(sheet, frame.id, box) != expected:
        return f"the sheet paints no frame reading {' | '.join(expected)}"
    if not _symbol_painted(sheet, frame.id, frame.characteristic, box):
        return f"its frame doesn't paint the {frame.characteristic} symbol"
    if not _compartments_painted(sheet, frame, box):
        return "its frame doesn't paint every compartment's strokes"
    placements = [f for f in sheet.frames if f.id == frame.id]
    if len(placements) != 1:
        return f"the sheet places {len(placements)} frames for it, not one"
    (placed,) = placements
    feature = sheet.features[frame.feature]
    if placed.feature != frame.feature:
        on = False
    elif frame.characteristic in RUNOUT:
        on = _joined_runout_leader(sheet, frame.id, feature)
    elif isinstance(feature, AxisFeature):
        on = _frame_on_size(sheet, box, placed)
    else:
        on = _frame_on_surface(sheet, frame.id, feature)
    return None if on else f"its painted frame isn't on {frame.feature}"


def _unrequested_frames(sheet: Sheet, frames: Sequence[ToleranceFrame]) -> list[Finding]:
    """A painted or placed frame, or a datum indicator, that the record doesn't ask for: each owner of a painted frame
    outline or symbol, and each placement, is a requested frame, a declared datum's indicator or a referenced note's
    flag (``NoteFlag.owner``)."""
    asked = {f.id for f in frames} | {f"datum_{d.label}" for d in requested_datums(sheet.record)}
    asked |= {f"note_flag_{note}" for note, _, _ in _expected_flags(sheet)}
    asked |= {f"edge_flag_{number}_{flag}" for number, flag, _ in _expected_edge_flags(sheet)}
    painted = {p.owner for p in sheet.annotations if p.role in {"frame", "symbol"}}
    placed = {f.id for f in sheet.frames}
    return [
        Finding(
            CHARACTERISTIC_MISSING,
            f"frame {owner}: the sheet paints or places a frame the record doesn't ask for",
        )
        for owner in sorted((painted | placed) - asked)
    ]


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


DOT_AREA_MIN_MM2 = 0.5 * math.pi * DOT_MM**2
"""The least area a surface dot encloses: half the nominal dot's disc, so a polygon of points that all coincide, or
that lie on one line, which a fill with no stroke leaves invisible, is no dot (``layout.surface_dot``)."""


def _area(points: Sequence[Point]) -> float:
    """The area a closed polygon encloses (the shoelace formula)."""
    pairs = zip(points, (*points[1:], points[0]), strict=True)
    return abs(sum(a.x * b.y - b.x * a.y for a, b in pairs)) / 2


def _dotted(sheet: Sheet, owner: str, tip: Point) -> bool:
    """Whether the owner paints exactly one dot, a filled terminator that encloses at least ``DOT_AREA_MIN_MM2`` and
    no wider than the nominal dot, and it is centred on ``tip``."""
    dots = [p for p in _owned(sheet.annotations, owner, Polygon, "arrow") if p.filled]
    if len(dots) != 1 or _area(dots[0].points) < DOT_AREA_MIN_MM2:
        return False
    xs, ys = [q.x for q in dots[0].points], [q.y for q in dots[0].points]
    centre = Point(sum(xs) / len(xs), sum(ys) / len(ys))
    return (centre - tip).length() <= ON_GEOMETRY_MM and max(xs) - min(xs) <= 2 * DOT_MM + ON_GEOMETRY_MM


def _on_surface(sheet: Sheet, profile: ProfileFrame, tip: Point) -> bool:
    """Whether ``tip`` is a point of the frame's surface that a view the sheet draws sees: one of the points the
    annotation model holds as that view's, each a witness point the resolved surface holds on its own faces."""
    surface = sheet.surfaces.get(profile.frame.feature)
    if surface is None or surface.id != profile.frame.feature:
        return False
    own = surface.part_witnesses(profile.part) if surface.parts else surface.witnesses
    return any(
        (sheet.views[view].to_sheet(point) - tip).length() <= ON_GEOMETRY_MM
        for view in profile.views
        if view in sheet.views
        for point in profile.anchors(view)
        if point in own
    )


def _profile_leader(sheet: Sheet, profile: ProfileFrame, box: Box) -> str | None:
    """Why the frame's own leader doesn't join it to its surface (ruling D6), or None: one leader, one end on the
    frame's outline, the other on a point of the surface a view sees, with the one dot there."""
    own = leaders(sheet.annotations, profile.owner)
    if len(own) != 1:
        return f"it paints {len(own)} leaders of its own, not one"
    ends = [(a, b) for a, b in ((own[0].a, own[0].b), (own[0].b, own[0].a)) if _on_outline(a, box)]
    if not ends:
        return "its leader doesn't start on the frame"
    if not any(_on_surface(sheet, profile, tip) for _, tip in ends):
        return f"its leader doesn't end on a point of {profile.frame.feature} that a view sees"
    if not any(_dotted(sheet, profile.owner, tip) for _, tip in ends):
        return "its leader doesn't end with one dot on the surface"
    return None


def _profile_message(sheet: Sheet, tolerance: Any, name: str, part: int) -> str | None:
    """Why the record's profile tolerance isn't painted on edge-connected surface ``part`` of its feature ``name``,
    or None: the frame the record asks for (``profile.record_frame``), its texts, symbol and strokes, and its own
    leader to that surface."""
    expected = record_frame(tolerance, name, part)
    where = f"tolerance {tolerance.id}: its frame on {name}" + (f" (surface {part + 1})" if part else "")
    profile = next((p for p in sheet.model.profiles if p.owner == expected.id), None)
    if profile is None or (profile.tolerance, profile.frame.feature, profile.part) != (
        tolerance.id,
        name,
        part,
    ):
        return f"{where}: the annotation model holds no frame of it on {name}"
    box = _painted_frame(sheet.annotations, expected.id)
    texts = [expected.zone, *expected.datums]
    if box is None or _frame_texts(sheet, expected.id, box) != texts:
        return f"{where}: the sheet paints no frame reading {' | '.join(texts)}"
    if not _symbol_painted(sheet, expected.id, PROFILE, box) or not _compartments_painted(
        sheet, expected, box
    ):
        return f"{where}: its frame doesn't paint the {PROFILE} symbol and every compartment's strokes"
    why = _profile_leader(sheet, profile, box)
    return None if why is None else f"{where}: {why}"


def _profile_note_holds(sheet: Sheet) -> bool:
    """Whether the sheet paints the profile note exactly once among its notes, whoever owns it, as a record note of
    its text may stand for it, when the record has a profile tolerance; and never, a record note's copy neither, when
    it has none, as no frame then gives the note its meaning (PR #1776 review r1)."""
    visible = [
        p.text.partition(". ")[2] for p in sheet.annotations if isinstance(p, Text) and p.role == "note"
    ]
    return visible.count(PROFILE_NOTE) == (1 if profile_tolerances(sheet.record) else 0)


def _profile_frames_asked(sheet: Sheet) -> list[tuple[Any, str, int]]:
    """Each frame the record's profile tolerances ask for: one on each edge-connected surface of each feature they
    control, as the resolved surface holds them (``SurfaceFeature.parts``)."""
    return [
        (tolerance, name, part)
        for tolerance in profile_tolerances(sheet.record)
        for name in tolerance.features
        for part in surface_parts(sheet.surfaces.get(name))
    ]


def _profile_findings(sheet: Sheet) -> list[Finding]:
    """Each record profile tolerance's frame on each surface it controls, and the note that the model is their true
    profile (ruling D6)."""
    messages = [_profile_message(sheet, *asked) for asked in _profile_frames_asked(sheet)]
    if not _profile_note_holds(sheet):
        messages.append(
            f"profiles: the sheet doesn't paint the note {PROFILE_NOTE!r} exactly once, and only then"
        )
    return [Finding(CHARACTERISTIC_MISSING, m) for m in messages if m is not None]


def _framed_once(sheet: Sheet) -> list[Any]:
    """The record's tolerances that paint one frame each: all but a profile's, which paints one on each surface it
    controls (``_profile_findings``)."""
    return [t for t in sheet.record.geometric_tolerances or () if _value(t.characteristic) != PROFILE]


def _tolerance_findings(sheet: Sheet) -> list[Finding]:
    """Each frame the record asks for, held to the record, not to the model that drew it: its symbol, zone and datum
    letters, painted and placed once on its own feature; and no frame the record doesn't ask for, a profile's frame
    on each of its surfaces among those it does (``_profile_findings``)."""
    frames = [requested_frame(t) for t in _framed_once(sheet)]
    findings = []
    for frame in frames:
        message = _frame_message(sheet, frame)
        if message is not None:
            findings.append(Finding(CHARACTERISTIC_MISSING, f"tolerance {frame.id}: {message}"))
    profiles = [record_frame(*asked) for asked in _profile_frames_asked(sheet)]
    return findings + _unrequested_frames(sheet, [*frames, *profiles])


DATUM_ALTITUDE_MM = ON_GEOMETRY_MM
"""The least a datum triangle's smallest altitude may be: below it the three corners are one point or one line, and
nothing filled is painted."""


def _spans_area(corners: tuple[Point, ...]) -> bool:
    """Whether three corners are distinct and span a triangle whose smallest altitude exceeds
    ``DATUM_ALTITUDE_MM``."""
    a, b, c = corners
    sides = [(b - a).length(), (c - b).length(), (a - c).length()]
    if min(sides) <= DATUM_ALTITUDE_MM:
        return False
    twice_area = abs((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y))
    return twice_area / max(sides) > DATUM_ALTITUDE_MM


def _triangles(sheet: Sheet, owner: str) -> list[Polygon]:
    """The owner's painted datum polygons that are a filled triangle with three distinct corners of non-zero area."""
    return [
        p
        for p in _owned(sheet.annotations, owner, Polygon, "datum")
        if p.filled and len(p.points) == 3 and _spans_area(tuple(p.points))
    ]


def _base_on_edge(view: View, feature: PlaneFeature, triangle: Polygon) -> bool:
    """Whether the triangle's base stands on the plane's own edge in ``view``: in a section both corners of the base
    on one continuous run of the plane's own trace, so no part of it overhangs a gap; in a view of the whole part the
    middle of the base on the line of the plane's projected corners."""
    trace = view.trace(feature.id)
    if trace is None:
        base = (triangle.points[0] + triangle.points[1]).scaled(0.5)
        return any(distance_to_segment(base, s) <= ON_GEOMETRY_MM for s in _plane_segments(view, feature))
    corners = triangle.points[:2]
    return any(
        all(distance_to_segment(corner, run) <= ON_GEOMETRY_MM for corner in corners)
        for run in runs(trace, ON_GEOMETRY_MM)
    )


def _on_plane(sheet: Sheet, owner: str, feature: Feature) -> list[Polygon]:
    """The owner's filled triangles that stand with their base on the plane's edge in a view that shows it
    edge-on (``_base_on_edge``)."""
    if not isinstance(feature, PlaneFeature):
        return []
    return [
        t
        for t in _triangles(sheet, owner)
        if any(
            edge_on(view, feature) and _base_on_edge(view, feature, t)
            for view in sheet.drawn_views  # a section draws a plane's edge on its own trace
        )
    ]


def _hangs_from(sheet: Sheet, triangle: Polygon, size: str) -> bool:
    """Whether the triangle hangs below the shoulder of the diameter ``size``, both corners of its base on that
    painted shoulder (ISO 5459: the indicator of a derived axis goes with its feature's size)."""
    shoulders = [s for s in leaders(sheet.annotations, size) if abs(s.a.y - s.b.y) <= ON_GEOMETRY_MM]
    return any(
        all(distance_to_segment(corner, s) <= ON_GEOMETRY_MM for corner in triangle.points[:2])
        and triangle.points[2].y > s.a.y + ON_GEOMETRY_MM
        for s in shoulders
    )


def _arrow_inside(sheet: Sheet, size: Dimension, end: Point, other: Point) -> bool:
    """Whether the diameter's one painted arrow at ``end`` of its dimension line lies inside the dimension span, its
    two back corners toward ``other``, so a datum beyond that end stands clear of it (ISO 129-1)."""
    run = end - other
    at_end = [
        arrow
        for arrow in _owned(sheet.annotations, size.id, Polygon, "arrow")
        if len(arrow.points) == 3 and (arrow.points[0] - end).length() <= ON_GEOMETRY_MM
    ]
    return len(at_end) == 1 and all(
        (corner - end).x * run.x + (corner - end).y * run.y < -ON_GEOMETRY_MM * run.length()
        for corner in at_end[0].points[1:]
    )


def _in_line(sheet: Sheet, triangle: Polygon, size: Dimension) -> bool:
    """Whether the triangle stands in line with the dimension line of the diameter ``size`` painted across the
    outline (``_painted_across``; ISO 5459, ISO 129-1): both corners of its base on one of its two painted extension
    lines, the base's middle at an end of its one painted dimension line, and its apex on that line's run beyond that
    end, away from the other end, with the arrow at that end inside the span (``_arrow_inside``), so it stands beyond
    the arrow and on no other dimension's line."""
    if not _painted_across(sheet, size.id, size):
        return False
    lines = [line.segment for line in _owned(sheet.annotations, size.id, Line, "dimension")]
    extensions = [line.segment for line in _owned(sheet.annotations, size.id, Line, "extension")]
    if len(lines) != 1 or len(extensions) != 2:
        return False
    dim_line, (a, b, apex) = lines[0], triangle.points
    middle = (a + b).scaled(0.5)
    on_extension = any(
        all(distance_to_segment(corner, e) <= ON_GEOMETRY_MM for corner in (a, b)) for e in extensions
    )
    for end, other in ((dim_line.a, dim_line.b), (dim_line.b, dim_line.a)):
        run = end - other
        beyond = (apex - end).x * run.x + (apex - end).y * run.y
        if (
            on_extension
            and (middle - end).length() <= ON_GEOMETRY_MM
            and distance_to_line(apex, dim_line) <= ON_GEOMETRY_MM
            and beyond > ON_GEOMETRY_MM * run.length()
            and _arrow_inside(sheet, size, end, other)
        ):
            return True
    return False


def _on_size(sheet: Sheet, owner: str, feature: str) -> list[Polygon]:
    """The owner's one filled triangle that stands on exactly one painted diameter, and that diameter its feature's:
    hanging below the diameter's shoulder (``_hangs_from``), or in line with its dimension line across the outline in
    a section (``_in_line``). Empty when it stands on none, on another feature's, or on two, or when the owner paints
    more than one: each datum drawn is on one feature and one dimension line."""
    triangles = _triangles(sheet, owner)
    if len(triangles) != 1:
        return []
    sizes = [d for d in sheet.model.dimensions if d.operation == "diameter" and d.detail is None]
    found = [
        size
        for size in sizes
        if _hangs_from(sheet, triangles[0], size.id) or _in_line(sheet, triangles[0], size)
    ]
    if len(found) != 1 or found[0].features != (feature,):
        return []
    return triangles


def _on_outline(point: Point, box: Box) -> bool:
    return box.grown(ON_GEOMETRY_MM).contains(Box(point.x, point.y, point.x, point.y)) and not box.shrunk(
        ON_GEOMETRY_MM
    ).contains(Box(point.x, point.y, point.x, point.y))


def _stemmed(sheet: Sheet, owner: str, box: Box, triangles: Sequence[Polygon]) -> bool:
    """Whether a datum's stem runs from the apex of one of its attached triangles to its frame."""
    return any(
        (stem.a - triangle.points[2]).length() <= ON_GEOMETRY_MM and _on_outline(stem.b, box)
        for stem in leaders(sheet.annotations, owner)
        for triangle in triangles
    )


def _datum_message(sheet: Sheet, datum: Datum) -> str | None:
    label, feature = datum.label, datum.feature
    owner = f"datum_{label}"
    box = _painted_frame(sheet.annotations, owner)
    texts = [t.text for t in _owned(sheet.annotations, owner, Text, "value") if box and box.contains(t.box)]
    if datum.role == "axis":
        attached = _on_size(sheet, owner, feature)
    else:
        attached = _on_plane(sheet, owner, sheet.features[feature])
    if box is None or texts != [label] or not attached:
        return f"datum {label}: the sheet paints no indicator {label} on {feature}"
    if not _stemmed(sheet, owner, box, attached):
        return f"datum {label}: its indicator has no stem from its triangle to its frame"
    return None


def _datum_findings(sheet: Sheet) -> list[Finding]:
    """Each datum the record declares, so each one a frame refers to, painted on its feature: the record, not the
    model that drew the sheet, says which indicators it holds."""
    messages = (_datum_message(sheet, datum) for datum in requested_datums(sheet.record))
    return [Finding(CHARACTERISTIC_MISSING, message) for message in messages if message is not None]


def _centre_findings(sheet: Sheet) -> list[Finding]:
    """The centre lines of each feature of size, an axis with a diameter or a frame, and of each arc whose centre a
    radius locates, in every view that holds it (a detail view holds the features inside its circle), stroke for
    stroke; and in a section, only where its kept side proves the feature's own wall (``keeps_axis``), there in the
    section that holds the feature's diameter across the outline."""
    sized = centred(sheet.model)
    painted = {repr(item(p)) for p in sheet.annotations if p.role == "centre"}
    findings = []
    for name in sorted(sized):
        feature = sheet.features[name]
        if not isinstance(feature, AxisFeature):
            continue
        for view_id, view in sheet.views.items():
            if holds(view, feature) and not {repr(item(p)) for p in centre_lines(view, feature)} <= painted:
                message = f"feature {name}: the sheet paints no centre line of it in view {view_id}"
                findings.append(Finding(CHARACTERISTIC_MISSING, message))
        findings += _section_centre_findings(sheet, feature, painted)
    return findings


def _section_centre_findings(sheet: Sheet, feature: AxisFeature, painted: set[str]) -> list[Finding]:
    """A section's centre lines of the feature: none where its kept side doesn't prove the feature's own wall, and
    all of them in a section that holds the feature's diameter across the outline."""
    across = {
        d.view
        for d in sheet.dimensions
        if d.operation == "diameter" and d.features == (feature.id,) and d.dimension_line is not None
    }
    findings = []
    for section in sheet.sections:
        strokes = {repr(item(p)) for p in centre_lines(section.view, feature)}
        if not keeps_axis(section.view, feature) and _stray_centre(sheet, section.view, feature):
            message = (
                f"feature {feature.id}: the sheet paints a centre line of it in section {section.id}, whose kept "
                "side doesn't hold its own wall"
            )
            findings.append(Finding(CHARACTERISTIC_MISSING, message))
        elif section.id in across and not strokes <= painted:
            message = f"feature {feature.id}: the sheet paints no centre line of it in section {section.id}"
            findings.append(Finding(CHARACTERISTIC_MISSING, message))
    return findings


def _stray_centre(sheet: Sheet, view: View, feature: AxisFeature) -> bool:
    """Whether the sheet paints, in ``view``, any stroke of the feature's centre line, whole or in part: a painted
    centre line owned by the feature that lies on the line of one the placer would draw there (within
    ``ON_GEOMETRY_MM``) and reaches into the view's box, grown by the overshoot. Its length doesn't matter."""
    reach = view.box.grown(CENTRE_OVERSHOOT_MM + ON_GEOMETRY_MM)
    would_be = [p.segment for p in centre_lines(view, feature) if isinstance(p, Line)]
    return any(
        distance_to_line(stroke.a, expected) <= ON_GEOMETRY_MM
        and distance_to_line(stroke.b, expected) <= ON_GEOMETRY_MM
        and segment_hits_box(stroke, reach)
        for stroke in (p.segment for p in _owned(sheet.annotations, centre_owner(feature.id), Line, "centre"))
        for expected in would_be
    )


def _texts(sheet: Sheet, owner: str, role: str) -> list[str]:
    return [t.text for t in _owned(sheet.annotations, owner, Text, role)]


def _model_note_holds(sheet: Sheet) -> bool:
    """Whether the sheet paints the model note as its features need: when the model defines any, its text exactly once
    among every note it paints, whoever owns it, as a record note of that text may stand for it; and otherwise no
    generated copy. Counting the generated notes alone would pass a sheet that shows the text twice."""
    generated = [text.partition(". ")[2] for text in _texts(sheet, "model", "note")]
    if not sheet.model.model_defined:
        return not generated
    visible = [
        p.text.partition(". ")[2] for p in sheet.annotations if isinstance(p, Text) and p.role == "note"
    ]
    return sum(is_model_note(text) for text in visible) == 1 and set(generated) <= {MODEL_NOTE}


def _note_findings(sheet: Sheet) -> list[Finding]:
    """The general texture, the notes and the edges' indication, as the annotation model words them."""
    model, findings = sheet.model, []
    if model.texture is not None and _texts(sheet, "texture", "value") != [model.texture.text]:
        message = f"surface_texture: the sheet paints no general texture {model.texture.text}"
        findings.append(Finding(CHARACTERISTIC_MISSING, message))
    elif model.texture is not None:
        expected = texture_symbol(model.texture, *texture_corner(sheet.frame, sheet.title_block))
        if _strokes([p for p in sheet.annotations if p.owner == "texture"]) != _strokes(expected):
            message = (
                f"surface_texture: the sheet doesn't paint every stroke of the {model.texture.text} symbol"
            )
            findings.append(Finding(CHARACTERISTIC_MISSING, message))
    painted = [text.partition(". ")[2] for text in _texts(sheet, "notes", "note")]
    for note in model.notes:
        if note not in painted:
            findings.append(Finding(CHARACTERISTIC_MISSING, f"note: the sheet doesn't paint {note!r}"))
    edges = [text.partition(". ")[2] for text in _texts(sheet, "edges", "note")]
    if model.edges is not None and edges != [model.edges.text]:
        message = f"edges: the sheet doesn't paint {model.edges.text!r}"
        findings.append(Finding(CHARACTERISTIC_MISSING, message))
    if not _model_note_holds(sheet):
        message = f"general sizes: the sheet doesn't paint the model note {MODEL_NOTE!r} exactly once, and only then"
        findings.append(Finding(CHARACTERISTIC_MISSING, message))
    texture = [text.partition(". ")[2] for text in _texts(sheet, "texture", "note")]
    if model.texture_open is not None and texture != [TEXTURE_OPEN_NOTE]:
        message = f"surface_texture: open: the sheet doesn't paint the general note {TEXTURE_OPEN_NOTE!r}"
        findings.append(Finding(CHARACTERISTIC_MISSING, message))
    return findings


def _field_findings(sheet: Sheet) -> list[Finding]:
    """Each title block value as the request and the record give it, and the Sheet field as the sheet's number of the
    drawing's count, ``n/m``, read from each sheet's painted title block."""
    findings = []
    for page in sheet.every_page:
        painted = title_values(page)
        findings += [
            Finding(
                CHARACTERISTIC_MISSING,
                f"title block {f.key}: the sheet paints {painted.get(f.key)!r}, not {f.value!r}",
            )
            for f in page.fields
            if painted.get(f.key) != f.value
        ]
        numbered = f"{page.number}/{sheet.count}"
        if painted.get("sheet") != numbered:
            message = (
                f"title block sheet: sheet {page.number} paints {painted.get('sheet')!r}, not {numbered!r}"
            )
            findings.append(Finding(CHARACTERISTIC_MISSING, message))
    return findings


def _expected_flags(sheet: Sheet) -> list[tuple[int, str, str]]:
    """The flag each record note with a ``reference`` asks for, as its 1-based position, the number the notes list
    paints it at and the feature it names (a datum label by its feature): from the record, so a flag the model and
    the painted list both lose is still missed."""
    record = sheet.record
    return [
        (index + 1, flag_number(index), feature_of(note.reference, record))
        for index, note in enumerate(record.notes or ())
        if note.reference is not None
    ]


def _flag_painted(sheet: Sheet, owner: str, number: str) -> str | None:
    """Why the flag isn't one frame holding ``number`` inside it, or None."""
    frames = _owned(sheet.annotations, owner, Rect, "frame")
    texts = _owned(sheet.annotations, owner, Text, "note")
    if [t.text for t in texts] != [number] or len(frames) != 1:
        return f"the sheet paints no one frame holding {number} for it"
    if not frames[0].box.grown(ON_GEOMETRY_MM).contains(texts[0].box):
        return f"its number {number} stands outside its frame"
    return None


def _stands_by(sheet: Sheet, flag: NoteFlag | EdgeFlag, witnesses: Collection[Any] | None) -> bool:
    """Whether the flag's painted frame is centred within ``FLAG_REACH_MM`` of a point of its feature that a view the
    sheet draws sees, and, with ``witnesses``, one of those."""
    box = _owned(sheet.annotations, flag.owner, Rect, "frame")[0].box
    at = Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    views = {**sheet.views, **{section.id: section.view for section in sheet.sections}}
    return any(
        (at - views[view].to_sheet(point)).length() <= FLAG_REACH_MM + 1e-6
        for view in flag.views
        if view in views
        for point in flag.anchors(view)
        if witnesses is None or point in witnesses
    )


def _flag_message(sheet: Sheet, note: int, number: str, feature: str) -> str | None:
    """Why the record note's flag isn't painted as ruling D4 asks: the number the notes list paints the note at, once,
    inside one square frame, whose centre stands within ``FLAG_REACH_MM`` of a point of the feature that a view the
    sheet draws sees."""
    where = f"note {note}: flag"
    listed = _texts(sheet, "notes", "note")
    text = sheet.model.notes[note - 1] if note <= len(sheet.model.notes) else None
    painted, _, said = listed[note].partition(". ") if note < len(listed) else ("", "", "")
    if text is None or said != text or painted != number:
        return f"{where}: the notes list doesn't paint the note as {number}"
    flag = next((f for f in sheet.model.flags if f.note == note), None)
    if flag is None or (flag.number, flag.feature) != (number, feature):
        return f"{where}: the annotation model holds no flag {number} by {feature} for its reference"
    why = _flag_painted(sheet, flag.owner, number)
    if why is not None:
        return f"{where}: {why}"
    if not _stands_by(sheet, flag, None):
        return (
            f"{where}: it stands farther than {FLAG_REACH_MM:g} mm from every point of {feature} a view sees"
        )
    return None


def _flag_findings(sheet: Sheet) -> list[Finding]:
    messages = (_flag_message(sheet, *expected) for expected in _expected_flags(sheet))
    return [Finding(CHARACTERISTIC_MISSING, m) for m in messages if m is not None]


def _expected_edge_flags(sheet: Sheet) -> list[tuple[str, int, Any]]:
    """The flag each painted line of the general note of rounds and edge breaks asks for on each surface it sizes
    (``edgenote.EdgePart``): the line's painted number, the flag's place among the line's, and that surface."""
    numbers = [text.partition(". ")[0] for text in _texts(sheet, EDGE_NOTE_OWNER, "note")]
    return [
        (number, flag, part)
        for number, line in zip(numbers, sheet.model.edge_notes, strict=False)
        for flag, part in enumerate(line.parts, start=1)
    ]


def _edge_flag_message(sheet: Sheet, number: str, flag: int, part: Any) -> str | None:
    """Why the line's flag doesn't mark its surface, or None: the annotation model's flag of that number on that
    surface, one frame holding the number, centred by a point of that surface a view sees (PR #1776 review r1)."""
    where = f"feature {part.feature}: its general note's flag {number}"
    owner = f"edge_flag_{number}_{flag}"
    held = next((f for f in sheet.model.edge_flags if f.owner == owner), None)
    if held is None or (held.number, held.feature, held.patches) != (number, part.feature, part.patches):
        return (
            f"{where}: the annotation model holds no flag {number} on its surface of patches {part.patches}"
        )
    why = _flag_painted(sheet, owner, number)
    if why is not None:
        return f"{where}: {why}"
    if not _stands_by(sheet, held, part.witnesses):
        return f"{where}: it stands farther than {FLAG_REACH_MM:g} mm from every point of that surface a view sees"
    return None


def _noted_face_messages(sheet: Sheet, wanted: set[str]) -> list[str]:
    """A dimension the sheet paints that names a noted feature, or another feature on one of its faces: an edge the
    note sizes gets no dimension of its own, whatever id names it (PR #1776 review r1)."""
    held = noted_faces(sheet.model.edge_notes)
    messages = []
    for d in sheet.dimensions:
        for name in d.features:
            feature = sheet.features.get(name)
            shared = sorted(set(held) & set(feature.faces)) if feature is not None else []
            if name in wanted or shared:
                noted_name = name if name in wanted else held[shared[0]]
                messages.append(
                    f"dimension {d.id}: it names {name}, on {noted_name}, whose presentation general_note puts its "
                    "size in the general note"
                )
    return messages


def _edge_note_findings(sheet: Sheet) -> list[Finding]:
    """The general note of rounds and edge breaks (bead bhn-xpml3): each feature the record puts in it is on one of
    the note's lines, each line is painted once as the annotation model words it, with its flag on each surface it
    sizes, so it binds its size to the marked edges only, and no dimension the sheet paints names such a feature or
    one of its faces, as an edge the note sizes gets none of its own."""
    wanted = noted(sheet.record)
    lines = sheet.model.edge_notes
    covered = {name for line in lines for name in line.features}
    messages = [
        f"feature {name}: presentation general_note: no line of the general note covers it"
        for name in sorted(wanted - covered)
    ]
    painted = [text.partition(". ")[2] for text in _texts(sheet, EDGE_NOTE_OWNER, "note")]
    if painted != [line.text for line in lines] or covered - wanted:
        texts = " and ".join(repr(line.text) for line in lines) or "no line"
        messages.append(
            f"edges: the sheet doesn't paint the general note {texts} as the record's features state it"
        )
    messages += [m for m in (_edge_flag_message(sheet, *each) for each in _expected_edge_flags(sheet)) if m]
    messages += [
        f"feature {name}: presentation general_note: the annotation model holds no surface of it for a flag to mark"
        for line in lines
        for name in line.features
        if not any(part.feature == name for part in line.parts)
    ]
    messages += _noted_face_messages(sheet, wanted)
    return [Finding(CHARACTERISTIC_MISSING, m) for m in messages]


def reconcile(sheet: Sheet) -> list[Finding]:
    """Each ``[drawing]`` requirement in the painted list, on its own feature, with its value and its tolerance; the
    findings of each one that isn't."""
    return (
        _dimension_findings(sheet)
        + _tolerance_findings(sheet)
        + _profile_findings(sheet)
        + _datum_findings(sheet)
        + _centre_findings(sheet)
        + _note_findings(sheet)
        + _edge_note_findings(sheet)
        + _flag_findings(sheet)
        + _field_findings(sheet)
    )


def check_sheet(sheet: Sheet) -> list[Finding]:
    return (
        lint_overlaps(sheet)
        + check_extension_lines(sheet)
        + check_frame_attachment(sheet)
        + check_title(sheet)
        + detail_checks.check_details(sheet)
        + reconcile(sheet)
        + check_sections(sheet)
        + _reference_findings(sheet)
    )


def _reference_findings(sheet: Sheet) -> list[Finding]:
    """Each rear view out of its projected place lettered with its reference arrow (``reference``), its letter taken
    by no other view of the sheet."""
    findings = reference.check_reference(detail.ordinary(sheet.views), sheet.references, sheet.annotations)
    shared = set(sheet.shared_letters())
    return findings + [
        Finding(
            CHARACTERISTIC_MISSING, f"view {r.view}: its letter {r.letter} names another view of the sheet"
        )
        for r in sheet.references
        if r.letter in shared
    ]
