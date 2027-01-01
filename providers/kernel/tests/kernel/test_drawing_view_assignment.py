# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each characteristic in the view that shows it best (design-v8.8 §M6.4d, bead bhn-bn3w.9.14): the placer tries a
characteristic's views ranked by ``layout.ranked``, its feature at true size or edge-on, no hidden edge under it,
its datum in the same view, ties to the earlier view, and keeps the first that has room.

The part is a 40 x 20 x 20 mm block, z 0 to 20, with a slot 5 deep cut from the top at x 10 to 20 in its rear half,
y 0 to 10, so the slot's floor at z 15 lies behind the block's full-height front half. The cases compose in process
on build123d shapes and hold every painted sheet to ``checks.check_sheet``, so a characteristic in another view is
credited only from what that view paints."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from test_drawing import SUITE

if SUITE != "build123d":
    pytest.skip("the drawing layer is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, _placed_views, compose  # noqa: E402
from benchhand_kernel.drawing.geometry import Box, Point, Segment  # noqa: E402
from benchhand_kernel.drawing.layout import clear, ranked  # noqa: E402
from benchhand_kernel.drawing.plan import View, ViewPlan, _projected  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Text  # noqa: E402
from benchhand_kernel.drawing.reference import Reference  # noqa: E402
from benchhand_kernel.drawing.resolved import PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, painted_list  # noqa: E402
from test_drawing_incline import DEFAULTS, TABLE, TITLE, _plane_patch  # noqa: E402


def _block() -> bd.Shape:
    """The block with its slot in the rear half, a ⌀4 bore through it down the z axis, and a ⌀4 cross bore through
    it along x at y -5, z 8, with a ⌀8 counterbore 5 deep from the left face."""
    block = bd.Pos(0, 0, 10) * bd.Box(40, 20, 20) - bd.Pos(15, 5, 17.5) * bd.Box(10, 10, 5)
    block -= bd.Pos(0, -5, 8) * bd.Rot(0, 90, 0) * bd.Cylinder(2, 40)
    block -= bd.Pos(-17.5, -5, 8) * bd.Rot(0, 90, 0) * bd.Cylinder(4, 5)
    return block - bd.Pos(0, 0, 10) * bd.Cylinder(2, 20)


FEATURES = {
    "bed_face": _plane_patch((-15.0, 5.0, 0.0), (0.0, 0.0, -1.0)),
    "top_face": _plane_patch((-15.0, 5.0, 20.0), (0.0, 0.0, 1.0)),
    "slot_floor": _plane_patch((15.0, 5.0, 15.0), (0.0, 0.0, 1.0)),
    "front_face": _plane_patch((-15.0, -10.0, 5.0), (0.0, -1.0, 0.0)),
    "side_face": _plane_patch((20.0, 2.0, 5.0), (1.0, 0.0, 0.0)),
    "left_face": _plane_patch((-20.0, 2.0, 5.0), (-1.0, 0.0, 0.0)),
    "cross_bore": _plane_patch((5.0, -5.0, 10.0), (0.0, 0.0, -1.0), "cylinder"),
    "counterbore": _plane_patch((-17.5, -5.0, 12.0), (0.0, 0.0, -1.0), "cylinder"),
    "bore": _plane_patch((2.0, 0.0, 10.0), (-1.0, 0.0, 0.0), "cylinder"),
}
SLOT_HEIGHT = {"id": "slot_height", "operation": "thickness", "features": ["slot_floor", "bed_face"]}
CROSS_DIAMETER = {"id": "cross_diameter", "operation": "diameter", "features": ["cross_bore"]}
COUNTERBORE_DIAMETER = {"id": "counterbore_diameter", "operation": "diameter", "features": ["counterbore"]}
CROSS_COAXIAL = {
    "id": "cross_coaxial",
    "characteristic": "coaxiality",
    "features": ["cross_bore"],
    "zone_mm": 0.1,
    "diameter_zone": True,
    "datum_frame": ["B"],
}


def _table(views: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    table = {
        key: copy.deepcopy(TABLE[key]) for key in ("type", "tolerance_policy", "edges", "surface_texture")
    }
    return table | {
        "datum_features": {"A": {"feature": "bed_face", "role": "plane"}},
        "coordinate_frame": {
            "origin": {"intersection": ["A", "bore"]},
            "z": {"normal_to": "A", "toward": "top_face"},
            "x": {"toward": "side_face"},
        },
        "views": views,
        "sheet": {"sizes": ["A3"], "orientation": "landscape", "scale": "2:1"},
        **more,
    }


FRONT = {"id": "front", "kind": "orthographic", "normal_to": "front_face"}
REAR = {"id": "rear", "kind": "orthographic", "opposite": "front"}
RIGHT = {"id": "right", "kind": "orthographic", "normal_to": "side_face"}
LEFT = {"id": "left", "kind": "orthographic", "opposite": "right"}


def _sheet(table: dict[str, Any]) -> Sheet:
    asked = Asked(
        ProjectPartDrawing.model_validate(table), ProjectProductDrawing.model_validate(DEFAULTS), (), False
    )
    sheet = compose(_block(), FEATURES, asked, TITLE)
    assert checks.check_sheet(sheet) == []
    return sheet


def _views(sheet: Sheet) -> dict[str, str]:
    """Each placed dimension's and frame's view, by id."""
    return {d.id: d.view for d in sheet.dimensions} | {f.id: f.view for f in sheet.frames}


def _painted_view(sheet: Sheet, owner: str) -> str:
    """The view whose box holds the feet of the owner's painted extension lines, read from the painted list."""
    painted = painted_list(sheet)
    feet = [
        item["a"]
        for item in painted["items"]
        if item["kind"] == "line" and item["owner"] == owner and item["role"] == "extension"
    ]
    assert feet

    def holds(box: dict[str, float], at: list[float]) -> bool:
        return box["x0"] - 1 <= at[0] <= box["x1"] + 1 and box["y0"] - 1 <= at[1] <= box["y1"] + 1

    (view,) = {v["id"] for v in painted["views"] for at in feet if holds(v["box"], at)}
    return view


def test_a_thickness_goes_to_the_later_view_that_sees_its_floor_s_edge_not_the_one_that_hides_it() -> None:
    """The front view sees the slot's floor edge-on behind the front half, a hidden edge; the rear view sees it
    visible. Record order puts the front first, and the score sends the thickness to the rear."""
    sheet = _sheet(_table([FRONT, REAR], dimensions=[SLOT_HEIGHT]))
    assert _views(sheet) == {"slot_height": "rear"}
    assert _painted_view(sheet, "slot_height") == "rear"


def test_a_tie_goes_to_the_earlier_view() -> None:
    """The bed and the top face are visible edge-on in both views, so the thickness between them ties and stays in
    the first, whichever of the two that is."""
    plate = {"id": "plate", "operation": "thickness", "features": ["top_face", "bed_face"]}
    assert _views(_sheet(_table([FRONT, REAR], dimensions=[plate]))) == {"plate": "front"}
    rear_first = [{"id": "rear", "kind": "orthographic", "normal_to": "side_face"}, FRONT]
    assert _views(_sheet(_table(rear_first, dimensions=[plate]))) == {"plate": "rear"}


def test_a_diameter_with_its_frame_goes_to_the_view_where_its_datum_stands() -> None:
    """Both side views look along the cross bore and see its whole rim, but only the left sees the counterbore's,
    datum B, whose indicator hangs from the counterbore's diameter. The cross bore's diameter with its coaxiality
    frame to B goes to the left, where B stands, though the right comes first."""
    dimensions = [CROSS_DIAMETER, COUNTERBORE_DIAMETER]
    table = _table([RIGHT, LEFT], dimensions=dimensions, geometric_tolerances=[CROSS_COAXIAL])
    table["datum_features"]["B"] = {"feature": "counterbore", "role": "axis"}
    sheet = _sheet(table)
    assert _views(sheet) == {
        "cross_diameter": "left",
        "counterbore_diameter": "left",
        "cross_coaxial": "left",
    }


def test_a_characteristic_moved_to_another_view_is_credited_only_from_that_view() -> None:
    """The thickness drawn in the rear view, its extension lines moved onto the front view's copy of the same
    edges, is no longer on its features' edges where it is drawn: ``drawing.characteristic_missing``."""
    sheet = _sheet(_table([FRONT, REAR], dimensions=[SLOT_HEIGHT]))
    front, rear = sheet.views["front"], sheet.views["rear"]
    by = front.origin - rear.origin
    moved = [
        Line(p.segment.__class__(p.segment.a + by, p.segment.b + by), p.width, p.role, p.owner, p.dash)
        if isinstance(p, Line) and p.owner == "slot_height"
        else p
        for p in sheet.annotations
    ]
    sheet.annotations = moved
    assert "drawing.characteristic_missing" in {f.code for f in checks.check_sheet(sheet)}


def test_a_pocket_s_detail_shows_the_hidden_edges_its_parent_view_draws() -> None:
    """A detail of the counterbore enlarges the left view round it, and keeps the hidden edges the view draws there:
    the vertical bore's dashed walls behind it, clipped to the detail's circle, and the sheet passes every check."""
    detail = {"id": "pocket", "kind": "detail", "feature": "counterbore", "scale": "5:1"}
    left = {"id": "left", "kind": "orthographic", "normal_to": "left_face"}
    sheet = _sheet(_table([left, detail], dimensions=[CROSS_DIAMETER]))
    view = sheet.views["pocket"]
    assert view.hidden
    assert "stroke-dasharray" in view.svg


def _edge_on_view(
    view_id: str, visible: list[tuple[float, float]], hidden: list[tuple[float, float]]
) -> View:
    """A front view of a floor at z 0 from x 0 to 10, seen edge-on along the sheet's x at y 0, which owns both its
    projected corners: ``visible`` and ``hidden`` are the x ranges of its strokes on that line."""
    plan = ViewPlan(view_id, (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "principal")
    drawn, dashed = (
        tuple(Segment(Point(a, 0.0), Point(b, 0.0)) for a, b in ranges) for ranges in (visible, hidden)
    )
    corners = ((FLOOR.id, (Point(0.0, 0.0), Point(10.0, 0.0))),)
    return View(plan, 1.0, Point(0, 0), drawn, dashed, (), "", Box(0, -1, 10, 1), edges=corners)


FLOOR = PlaneFeature(
    "floor",
    (0.0, 0.0, 1.0),
    (5.0, 0.0, 0.0),
    ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 5.0, 0.0), (0.0, 5.0, 0.0)),
    (5.0, 2.5, 0.0),
)


def test_a_plane_whose_corners_are_visible_but_whose_middle_is_hidden_is_not_clear() -> None:
    """Both projected corners of the floor are its own and visible, but the stretch between x 4 and 6 is a hidden
    stroke: the corners alone are point evidence, so the view is not clear, and the view that draws the whole span
    visible ranks first."""
    broken = _edge_on_view("broken", [(0.0, 4.0), (6.0, 10.0)], [(4.0, 6.0)])
    whole = _edge_on_view("whole", [(0.0, 10.0)], [])
    assert not clear(broken, FLOOR)
    assert clear(whole, FLOOR)
    assert list(ranked({"broken": broken, "whole": whole}, ["floor"], [], {"floor": FLOOR})) == [
        "whole",
        "broken",
    ]


def test_a_tie_goes_to_the_earlier_record_view_though_the_rear_view_is_placed_last() -> None:
    """The rear view is placed right of every other view, so it is positioned after the side, but it comes before
    the side in the record: a tie in the score goes to it."""
    front = ViewPlan("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "principal")
    rear = _projected("rear", (0.0, 1.0, 0.0), front, "first_angle")
    side = _projected("side", (1.0, 0.0, 0.0), front, "first_angle")
    placed = _placed_views(_block(), [front, rear, side], 1.0)
    assert placed["rear"].box.x0 > placed["side"].box.x1  # positioned last, right of the side
    assert list(ranked(placed, ["unknown"], [], {})) == ["front", "rear", "side"]


RELIEVED = [FRONT, RIGHT, REAR]
"""Seen from the right, on the front's left in first angle, and from the rear, right of every view in the front's
row."""


def _relieved_table() -> dict[str, Any]:
    """On A4 at 2:1, with no edges or texture notes, which would run under the title block there."""
    table = _table(RELIEVED) | {"sheet": {"sizes": ["A4"], "orientation": "landscape", "scale": "2:1"}}
    return {key: value for key, value in table.items() if key not in ("edges", "surface_texture")}


def test_a_rear_view_with_no_room_in_the_row_is_lettered_and_packed_under_the_projected_views() -> None:
    """At 2:1 on A4 the front's row of the right, front and rear views is wider than the drawing area: the rear view
    goes below every other view, lettered B, the first letter datum A doesn't take (bead bhn-ap1t7, as the prototype
    reserves the datum letters), with a reference arrow B on the right view, the first in record order
    that sees its direction in its plane, pointing the way it is seen. The other views keep their projected places."""
    sheet = _sheet(_relieved_table())
    assert sheet.references == (Reference("rear", "right", "B"),)
    views = sheet.views
    rear, right, front = views["rear"], views["right"], views["front"]
    assert rear.box.y0 > max(v.box.y1 for k, v in views.items() if k != "rear")
    assert front.origin.y == right.origin.y, "projected views keep their row"
    assert right.box.x1 < front.box.x0, "and their side"
    labels = [p for p in sheet.annotations if p.owner == "view_rear" and isinstance(p, Text)]
    assert [t.text for t in labels] == ["B", "B"]
    (over,) = [t for t in labels if front.box.y1 < t.box.y0 and t.box.y1 <= rear.box.y0]
    assert rear.box.x0 <= over.box.x0 <= over.box.x1 <= rear.box.x1
    (head,) = [p for p in sheet.annotations if p.owner == "view_rear" and isinstance(p, Polygon)]
    tip = head.points[0]
    assert right.box.y0 <= tip.y <= right.box.y1 and right.box.x1 < tip.x < front.box.x0, (
        "beside the right view"
    )
    assert all(p.x > tip.x for p in head.points[1:]), "pointing at it, the way the rear view is seen"


def test_a_rear_view_with_room_stays_in_the_row_with_no_letter() -> None:
    """On A2 at 2:1 the row fits, so the rear view stays right of every other view, level with the front."""
    sheet = _sheet(
        _table(RELIEVED) | {"sheet": {"sizes": ["A2"], "orientation": "landscape", "scale": "2:1"}}
    )
    views = sheet.views
    assert sheet.references == ()
    assert views["rear"].origin.y == views["front"].origin.y
    assert views["rear"].box.x0 > max(v.box.x1 for k, v in views.items() if k != "rear")
    assert not [p for p in sheet.annotations if p.owner == "view_rear"]


def test_a_rear_view_out_of_its_place_without_its_arrow_and_letters_is_characteristic_missing() -> None:
    """The relieved sheet with its reference arrow and letters taken off the painted list fails the check."""
    sheet = _sheet(_relieved_table())
    sheet.annotations = [p for p in sheet.annotations if p.owner != "view_rear"]
    assert [f.message for f in checks.check_sheet(sheet) if f.code == "drawing.characteristic_missing"] == [
        "view rear: out of its projected place: the sheet doesn't paint its letter B over it and by its arrow"
    ]
    sheet.references = ()
    assert [f.message for f in checks.check_sheet(sheet) if f.code == "drawing.characteristic_missing"] == [
        "view rear: out of its projected place, with no reference arrow and letter"
    ]
