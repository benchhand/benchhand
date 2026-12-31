# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""New linear dimensions (bead bhn-hdcaj.36, batch D): a ``location`` of a plane from the coordinate frame's origin
plane parallel to it (the lead's ruling D9), a ``length`` of a bore between its ends, a ``thickness`` from a blind
bore's floor, and a stated ``deviation_mm`` tolerance.

The part is a 40 x 20 x 20 mm block, z 0 to 20, its bed face datum A. A step 5 mm deep is cut from the top at x 10
to 20, so the step face lies at z 15, and a blind ⌀10 bore runs down the z axis from the top face to its floor at
z 8. The one orthographic view looks down on the top face, so it sees every plane face-on: only the section through
the bore's axis sees them edge-on, on their own traces, and the bore's own wall. The cases compose in process on
build123d shapes; ``test_drawing_frame`` holds the lamp's."""

from __future__ import annotations

import copy
import dataclasses
from typing import Any

import pytest
from test_drawing import SUITE

if SUITE != "build123d":
    pytest.skip("the drawing layer is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.drawing.annotations_schema import DrawingAnnotations  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks, detail_draw  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.extension import EXTENSION_GAP_MM, ON_GEOMETRY_MM  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.fits import Fit  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment  # noqa: E402
from benchhand_kernel.drawing.layout import outline_reach  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Text  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_features  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature, PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from test_drawing_incline import DEFAULTS, TABLE, TITLE, _plane_patch  # noqa: E402


def _block(cross: bool = False) -> bd.Shape:
    """The block with its step and its blind bore; with ``cross``, a ⌀8 bore along x through it at z 10 instead,
    and a ⌀6 bore down from the top face that ends on it."""
    block = bd.Pos(0, 0, 10) * bd.Box(40, 20, 20) - bd.Pos(15, 0, 17.5) * bd.Box(10, 20, 5)
    if cross:
        return (
            block
            - bd.Pos(0, 0, 10) * bd.Rot(0, 90, 0) * bd.Cylinder(4, 40)
            - bd.Pos(0, 0, 15) * bd.Cylinder(3, 10)
        )
    return block - bd.Pos(0, 0, 14) * bd.Cylinder(5, 12)


def _patch(support: str, point: tuple[float, ...], normal: tuple[float, ...]) -> dict[str, Any]:
    return {"support_type": support, "point_mm": list(point), "normal": list(normal)}


FEATURES = {
    "bed_face": _plane_patch((-15.0, 5.0, 0.0), (0.0, 0.0, -1.0)),
    "top_face": _plane_patch((-15.0, 5.0, 20.0), (0.0, 0.0, 1.0)),
    "step_face": _plane_patch((15.0, 5.0, 15.0), (0.0, 0.0, 1.0)),
    "step_riser": _plane_patch((10.0, 5.0, 17.5), (1.0, 0.0, 0.0)),
    "front_face": _plane_patch((-15.0, -10.0, 5.0), (0.0, -1.0, 0.0)),
    "bore": {
        "locator": {
            "patches": [
                _patch("cylinder", (5.0, 0.0, 14.0), (-1.0, 0.0, 0.0)),
                _patch("plane", (1.0, 1.0, 8.0), (0.0, 0.0, 1.0)),
            ]
        }
    },
}
CROSS_FEATURES = {
    "bed_face": FEATURES["bed_face"],
    "top_face": FEATURES["top_face"],
    "step_face": FEATURES["step_face"],
    "cross_bore": _plane_patch((5.0, 0.0, 6.0), (0.0, 0.0, 1.0), "cylinder"),
    "bore": _plane_patch((3.0, 0.0, 17.0), (-1.0, 0.0, 0.0), "cylinder"),
}
STEP_HEIGHT = {
    "id": "step_height",
    "operation": "location",
    "features": ["step_face"],
    "tolerance": {"deviation_mm": [0.0, 0.1]},
}
BORE_DEPTH = {"id": "bore_depth", "operation": "length", "features": ["bore"]}
FLOOR_THICKNESS = {"id": "floor_thickness", "operation": "thickness", "features": ["bore", "bed_face"]}


def _table(dimensions: list[dict[str, Any]]) -> dict[str, Any]:
    """The view of the top face and a section through the bore's axis, in a frame on datum A and the bore."""
    table = {
        key: copy.deepcopy(TABLE[key]) for key in ("type", "tolerance_policy", "edges", "surface_texture")
    }
    return table | {
        "datum_features": {"A": {"feature": "bed_face", "role": "plane"}},
        "coordinate_frame": {
            "origin": {"intersection": ["A", "bore"]},
            "z": {"normal_to": "A", "toward": "top_face"},
            "x": {"toward": "step_face"},
        },
        "views": [
            {"id": "top", "kind": "orthographic", "normal_to": "top_face"},
            {"id": "section_a", "kind": "section", "through": ["bore"]},
        ],
        "dimensions": dimensions,
        "sheet": {"sizes": ["A3"], "orientation": "landscape", "scale": "2:1"},
    }


def _compose(
    table: dict[str, Any], cross: bool = False, fits: tuple[Fit, ...] = (), fit_diameters: bool = False
) -> Sheet:
    asked = Asked(
        ProjectPartDrawing.model_validate(table),
        ProjectProductDrawing.model_validate(DEFAULTS),
        fits,
        fit_diameters,
    )
    return compose(_block(cross), CROSS_FEATURES if cross else FEATURES, asked, TITLE)


def _refusal(table: dict[str, Any], cross: bool = False, fits: tuple[Fit, ...] = ()) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as refusal:
        _compose(table, cross, fits)
    return [(f.code, f.message) for f in refusal.value.findings]


@pytest.fixture(scope="module")
def sheet() -> Sheet:
    return _compose(_table([STEP_HEIGHT, BORE_DEPTH, FLOOR_THICKNESS]))


def _owned(sheet: Sheet, owner: str, kind: type, role: str) -> list:
    return [p for p in sheet.annotations if isinstance(p, kind) and p.owner == owner and p.role == role]


def test_a_location_a_bore_s_length_and_a_thickness_from_its_floor_are_drawn_in_the_section_and_pass_every_check(
    sheet: Sheet,
) -> None:
    """The step face lies 15 above datum A, the frame's origin plane parallel to it, and is drawn with its stated
    tolerance; the bore runs 12 from its floor to the top face; its floor is 8 above the bed face. Only the section
    sees them, so all three are drawn there, and the sheet's checks find nothing."""
    assert checks.check_sheet(sheet) == []
    assert {d.id: d.view for d in sheet.dimensions} == dict.fromkeys(
        ("step_height", "bore_depth", "floor_thickness"), "section_a"
    )
    painted = {
        d: [t.text for t in _owned(sheet, d, Text, "value")]
        for d in ("step_height", "bore_depth", "floor_thickness")
    }
    assert painted == {"step_height": ["15 +0.1/0"], "bore_depth": ["12"], "floor_thickness": ["8"]}
    measured = {d.id: d.features for d in sheet.model.dimensions}
    assert measured == {
        "step_height": ("bed_face", "step_face"),
        "bore_depth": ("bore",),
        "floor_thickness": ("bore.floor", "bed_face"),
    }


def test_the_annotation_model_names_the_record_s_features_and_validates_with_its_location(
    sheet: Sheet,
) -> None:
    """The contract lists what the record names, never the floor's internal id, and takes ``location``."""
    model = DrawingAnnotations.model_validate(sheet.model.contract())
    features = {d.id: list(d.features) for d in model.dimensions}
    assert features == {
        "step_height": ["step_face"],
        "bore_depth": ["bore"],
        "floor_thickness": ["bore", "bed_face"],
    }


def test_the_bore_s_length_leaves_its_own_wall_at_the_floor_and_the_top_face_s_outline_at_the_mouth(
    sheet: Sheet,
) -> None:
    """At the floor the extension line starts 1 mm beyond the wall's end, through the cut material. At the mouth
    the top face's outline runs on from the wall's end along the extension line's own line, so the outline is that
    part of it, and the painted line starts 1 mm beyond the outline's far end, where the step drops away."""
    (section,) = sheet.sections
    view = section.view
    extensions = sorted(
        (line.segment for line in _owned(sheet, "bore_depth", Line, "extension")), key=lambda s: s.a.y
    )
    mouth, floor = extensions
    outward = Point(-1.0, 0.0) if mouth.b.x < mouth.a.x else Point(1.0, 0.0)
    side = min(
        (5.0, -5.0),
        key=lambda x: (view.to_sheet((x, 0.0, 8.0)) + outward.scaled(EXTENSION_GAP_MM) - floor.a).length(),
    )
    wall_floor = view.to_sheet((side, 0.0, 8.0))
    outline_end = view.to_sheet(
        (10.0 if side > 0 else -20.0, 0.0, 20.0)
    )  # the step's riser, or the block's end
    assert (floor.a - (wall_floor + outward.scaled(EXTENSION_GAP_MM))).length() <= ON_GEOMETRY_MM
    assert (mouth.a - (outline_end + outward.scaled(EXTENSION_GAP_MM))).length() <= ON_GEOMETRY_MM


def test_an_outline_serves_as_an_extension_line_only_where_it_continues_the_wall_s_end_exactly(
    sheet: Sheet,
) -> None:
    """From a wall end at (0, 0), an outline to (10, 0) continues it; a segment from (10, 0.008) to (30, 0.008) lies
    near that line but doesn't meet the first, so the reach stops at (10, 0), not at the second edge's far end
    (PR #1537 review r1, P0)."""
    (section,) = sheet.sections
    view = dataclasses.replace(
        section.view,
        lines=(Segment(Point(0.0, 0.0), Point(10.0, 0.0)), Segment(Point(10.0, 0.008), Point(30.0, 0.008))),
    )
    assert outline_reach(view, Point(0.0, 0.0), Point(1.0, 0.0)) == Point(10.0, 0.0)


def test_a_length_whose_extension_line_leaves_an_edge_that_only_lies_near_the_outline_is_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The mouth's outline is redrawn to run from the wall's end to its far corner, and a visible edge 0.008 mm off
    its line runs on from there, as the review's (0, 0)-(10, 0) and (10, 0.008)-(30, 0.008) do. The mouth's extension
    line, painted from that edge's far end, leaves no end of the bore's own wall: the edge doesn't continue it."""
    (section,) = sheet.sections
    extensions = sorted(
        (line.segment for line in _owned(sheet, "bore_depth", Line, "extension")), key=lambda s: s.a.y
    )
    mouth = extensions[0]
    outward = (mouth.b - mouth.a).unit()
    reach = mouth.a - outward.scaled(EXTENSION_GAP_MM)
    wall = min(
        (
            p
            for p in (section.view.to_sheet((x, 0.0, 20.0)) for x in (5.0, -5.0))
            if _along(reach - p, outward) > 0
        ),
        key=lambda p: _along(reach - p, outward),
    )
    on_line = [
        s
        for s in (*section.view.visible, *section.view.lines)
        if abs(s.a.y - reach.y) <= 0.05 and abs(s.b.y - reach.y) <= 0.05
    ]
    near = Segment(reach + Point(0.0, 0.008), reach + Point(0.0, 0.008) + outward.scaled(10.0))
    moved = Segment(
        near.b + outward.scaled(EXTENSION_GAP_MM), near.b + outward.scaled(EXTENSION_GAP_MM + 3.0)
    )
    kept = tuple(s for s in section.view.visible if s not in on_line)
    lines = tuple(s for s in section.view.lines if s not in on_line)
    view = dataclasses.replace(
        section.view,
        visible=(*kept, Segment(wall, reach), near),
        lines=(*lines, Segment(wall, reach), near),
    )
    annotations = [
        dataclasses.replace(p, segment=moved)
        if isinstance(p, Line) and p.owner == "bore_depth" and p.segment == mouth
        else p
        for p in sheet.annotations
    ]
    tampered = dataclasses.replace(
        sheet, sections=[dataclasses.replace(section, view=view)], annotations=annotations
    )
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension bore_depth: its painted extension lines don't leave the ends of bore's own wall in a section",
        )
    ]


def _along(p: Point, direction: Point) -> float:
    return p.x * direction.x + p.y * direction.y


def _shifted(p: Any, by: Point) -> Any:
    if isinstance(p, Polygon):
        return dataclasses.replace(p, points=tuple(q + by for q in p.points))
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
    box = p.box
    return dataclasses.replace(
        p,
        box=dataclasses.replace(box, x0=box.x0 + by.x, x1=box.x1 + by.x, y0=box.y0 + by.y, y1=box.y1 + by.y),
    )


def test_a_length_whose_extension_lines_moved_off_the_wall_s_ends_is_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The length's extension lines, dimension line, arrows and value slid 1 mm along the axis: the marks still join,
    but neither extension line leaves an end of the bore's own wall."""
    by = Point(0.0, 1.0)
    tampered = dataclasses.replace(
        sheet,
        annotations=[_shifted(p, by) if p.owner == "bore_depth" else p for p in sheet.annotations],
    )
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension bore_depth: its painted extension lines don't leave the ends of bore's own wall in a section",
        )
    ]


def test_a_location_painted_without_its_stated_tolerance_is_characteristic_missing(sheet: Sheet) -> None:
    """The model and the painted value both drop the record's +0.1/0: the reconciliation reads the tolerance from
    the record, so the agreement of the two doesn't hide it."""
    model = dataclasses.replace(
        sheet.model,
        dimensions=tuple(
            dataclasses.replace(d, tolerance="") if d.id == "step_height" else d
            for d in sheet.model.dimensions
        ),
    )
    annotations = [
        dataclasses.replace(p, text="15")
        if isinstance(p, Text) and p.owner == "step_height" and p.role == "value"
        else p
        for p in sheet.annotations
    ]
    tampered = dataclasses.replace(sheet, model=model, annotations=annotations)
    assert [(f.code, f.message) for f in checks.reconcile(tampered)] == [
        (
            "drawing.characteristic_missing",
            "dimension step_height: the sheet paints 15 without its stated tolerance +0.1/0",
        )
    ]


def test_a_blind_bore_resolves_its_floor_as_a_plane_and_its_square_ends() -> None:
    """The bore's floor is a plane of its own, square to the axis at z 8, and both ends of its wall are whole
    circles square to the axis. A ⌀6 bore that ends on a cross bore is trimmed by that bore's cylinder, so its end
    is no square one, and a through bore has no floor."""
    resolved = resolve_features(_block(), FEATURES, {"bore"})
    bore, floor = resolved["bore"], resolved["bore.floor"]
    assert isinstance(bore, AxisFeature) and bore.square_ends
    assert isinstance(floor, PlaneFeature) and floor.exact_normal == pytest.approx((0.0, 0.0, 1.0))
    assert floor.point == pytest.approx((0.0, 0.0, 8.0))
    crossed = resolve_features(_block(True), CROSS_FEATURES, {"bore", "cross_bore"})
    assert set(crossed) == {"bore", "cross_bore"}
    assert isinstance(crossed["bore"], AxisFeature) and not crossed["bore"].square_ends


def test_a_note_s_reference_to_a_bore_s_floor_is_refused_as_no_feature_of_features_json() -> None:
    """The sheet derives ``bore.floor`` from the bore (above), but features.json holds no faces of its own for it,
    so a note's flag has nothing of it to stand by: a named refusal, not a crash (PR #1615 review r1, P1)."""
    table = _table([FLOOR_THICKNESS]) | {
        "notes": [{"kind": "general", "text": "Leave the floor as printed.", "reference": "bore.floor"}]
    }
    assert _refusal(table) == [
        (
            "drawing.feature_unknown",
            "note 1: reference bore.floor: no flag can stand by it: feature bore.floor: features.json names no "
            "such feature of the part",
        )
    ]


def test_a_length_of_a_bore_trimmed_by_another_bore_is_unsupported() -> None:
    """The ⌀6 bore's lower end is where the cross bore's cylinder cuts it: no one plane square to its axis ends it,
    so no one length lies between its ends."""
    table = _table([BORE_DEPTH])
    table["coordinate_frame"]["origin"] = {"intersection": ["A", "bore"]}
    assert _refusal(table, cross=True) == [
        (
            "drawing.unsupported",
            "dimension bore_depth: length: bore's wall doesn't end in a whole circle square to its axis at each "
            "end, so no one length lies between its ends",
        )
    ]


def test_a_thickness_from_a_bore_with_no_floor_is_unsupported() -> None:
    table = _table([{"id": "web", "operation": "thickness", "features": ["cross_bore", "bed_face"]}])
    assert _refusal(table, cross=True) == [
        (
            "drawing.unsupported",
            "dimension web: thickness: cross_bore is no blind bore closed by a floor of its own, so it gives no "
            "plane to measure from",
        )
    ]


def test_a_location_of_two_planes_is_unsupported() -> None:
    """A location states where one plane lies from its origin plane; two named planes would be a plane separation."""
    table = _table([{"id": "both", "operation": "location", "features": ["step_face", "top_face"]}])
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "dimension both: location: the sheet locates one plane from its origin plane, not 2",
        )
    ]


def test_a_location_of_a_plane_no_origin_plane_parallels_is_unsupported() -> None:
    """The step's riser is square to x, and the frame's x axis is only toward the step: no plane of the origin
    that an axis is normal to lies parallel to the riser."""
    table = _table([{"id": "riser", "operation": "location", "features": ["step_riser"]}])
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "dimension riser: location: no plane of the coordinate frame's origin that an axis of the frame is "
            "normal to lies parallel to step_riser, so no origin plane gives its location",
        )
    ]


@pytest.mark.parametrize(
    ("tolerance", "expected"),
    [
        (
            {"deviation_mm": [0.1, 0.0]},
            (
                "drawing.tolerance_invalid",
                "dimension step_height: tolerance: the lower deviation 0.1 is not below the upper 0, so it states "
                "no zone",
            ),
        ),
        (
            {"policy": "fdm_bureau"},
            (
                "drawing.unsupported",
                "dimension step_height: the sheet draws a tolerance stated as deviation_mm, not a policy of its own",
            ),
        ),
    ],
)
def test_a_tolerance_with_no_zone_or_a_policy_of_its_own_is_refused(
    tolerance: dict[str, Any], expected: tuple[str, str]
) -> None:
    assert _refusal(_table([STEP_HEIGHT | {"tolerance": tolerance}])) == [expected]


def test_a_stated_tolerance_on_a_size_that_takes_a_fit_too_is_table_invalid() -> None:
    """A fit on the bed face would follow the floor's thickness, and the record states a tolerance for it as well:
    one size would carry two limits."""
    stated = FLOOR_THICKNESS | {"tolerance": {"deviation_mm": [-0.1, 0.1]}}
    assert _refusal(_table([stated]), fits=(Fit("bed_face", "IF-001", None, None, -0.2, 0.2),)) == [
        (
            "drawing.table_invalid",
            "dimension floor_thickness: it states the tolerance \u00b10.1, and a fit on its features states "
            "\u00b10.2, so the sheet would paint two limits for one size",
        )
    ]


def test_a_view_of_the_whole_part_that_sees_the_floor_edge_on_takes_no_thickness_from_it() -> None:
    """A front view sees every plane of the block edge-on, the floor too, but the floor lies inside the block, so the
    front view draws it hidden: the thickness from it goes to the section, where the cut meets the floor's own face,
    and the step's location, whose planes the front view draws, stays in the front view."""
    table = _table([STEP_HEIGHT, FLOOR_THICKNESS])
    table["views"].insert(1, {"id": "front", "kind": "orthographic", "normal_to": "front_face"})
    sheet = _compose(table)
    assert checks.check_sheet(sheet) == []
    assert {d.id: d.view for d in sheet.dimensions} == {
        "step_height": "front",
        "floor_thickness": "section_a",
    }


def _shaft(notch: bool) -> bd.Shape:
    """An R50 shaft, z -20 to 20, with a flat at x 48 between z -5 and 5 for the frame's x axis; with ``notch``, a
    slot 4.2e-5 mm wide and 1 mm deep through its top rim at +y, so the rim there lacks 8.4e-7 rad of its turn."""
    shaft = bd.Cylinder(50, 40) - bd.Pos(50, 0, 0) * bd.Box(4, 40, 10)
    return shaft - bd.Pos(0, 50, 20) * bd.Box(4.2e-5, 2, 2) if notch else shaft


SHAFT_FEATURES = {
    "bed_face": _plane_patch((10.0, 5.0, -20.0), (0.0, 0.0, -1.0)),
    "top_face": _plane_patch((10.0, 5.0, 20.0), (0.0, 0.0, 1.0)),
    "flat": _plane_patch((48.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
    "shaft": _plane_patch((-50.0, 0.0, 0.0), (-1.0, 0.0, 0.0), "cylinder"),
}


def _shaft_table() -> dict[str, Any]:
    """The shaft's top view and a section through its axis, in the x-z plane, away from the notch."""
    table = _table([{"id": "shaft_length", "operation": "length", "features": ["shaft"]}])
    return table | {
        "coordinate_frame": {
            "origin": {"intersection": ["A", "shaft"]},
            "z": {"normal_to": "A", "toward": "top_face"},
            "x": {"toward": "flat"},
        },
        "views": [
            {"id": "top", "kind": "orthographic", "normal_to": "top_face"},
            {"id": "section_a", "kind": "section", "through": ["shaft"]},
        ],
        "sheet": {"sizes": ["A3"], "orientation": "landscape", "scale": "1:2"},
    }


def _shaft_sheet(notch: bool) -> Sheet:
    asked = Asked(
        ProjectPartDrawing.model_validate(_shaft_table()), ProjectProductDrawing.model_validate(DEFAULTS), ()
    )
    return compose(_shaft(notch), SHAFT_FEATURES, asked, TITLE)


def test_a_shaft_whose_rims_are_whole_is_drawn_its_length_between_them() -> None:
    sheet = _shaft_sheet(notch=False)
    assert checks.check_sheet(sheet) == []
    assert [d.text for d in sheet.model.dimensions] == ["40"]


def test_a_length_of_a_shaft_with_a_notch_through_one_rim_is_unsupported() -> None:
    """The notch takes 8.4e-7 rad of the top rim, less than any arc-sum tolerance would miss, and the section away
    from it still shows both nominal ends. The rim's arcs leave two vertices that end one arc each, so no closed
    cycle of trim edges ends the wall there (PR #1537 review r1, P0)."""
    with pytest.raises(DrawingRefused) as refusal:
        _shaft_sheet(notch=True)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "dimension shaft_length: length: shaft's wall doesn't end in a whole circle square to its axis at each "
            "end, so no one length lies between its ends",
        )
    ]
    shaft = resolve_features(_shaft(True), SHAFT_FEATURES, {"shaft"})["shaft"]
    assert isinstance(shaft, AxisFeature) and shaft.rims is None


def test_a_thickness_from_a_bore_s_floor_to_a_face_on_its_open_side_is_unsupported() -> None:
    """The top face lies on the bore's open side of its floor, 12 above it: between them is the bore's cavity, not
    the floor's material (PR #1537 review r1, P0)."""
    table = _table([FLOOR_THICKNESS | {"features": ["bore", "top_face"]}])
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "dimension floor_thickness: thickness: top_face isn't a face opposite bore's floor on the material side "
            "of it, so no thickness of the floor lies between them",
        )
    ]


def test_a_thickness_from_a_floor_a_through_hole_runs_on_through_is_unsupported() -> None:
    """A ⌀4 hole drilled on through the floor leaves it an annulus, which the bore's features still name: it closes
    no blind bore, so no floor of the bore is proven, as none is at a through counterbore's shoulder."""
    block = _block() - bd.Pos(0, 0, 4) * bd.Cylinder(2, 8)
    bore = {
        "locator": {
            "patches": [
                _patch("cylinder", (5.0, 0.0, 14.0), (-1.0, 0.0, 0.0)),
                _patch("plane", (3.5, 0.0, 8.0), (0.0, 0.0, 1.0)),
            ]
        }
    }
    resolved = resolve_features(block, FEATURES | {"bore": bore}, {"bore"})
    assert set(resolved) == {"bore"}
    asked = Asked(
        ProjectPartDrawing.model_validate(_table([FLOOR_THICKNESS])),
        ProjectProductDrawing.model_validate(DEFAULTS),
        (),
    )
    with pytest.raises(DrawingRefused) as refusal:
        compose(block, FEATURES | {"bore": bore}, asked, TITLE)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "dimension floor_thickness: thickness: bore is no blind bore closed by a floor of its own, so it gives "
            "no plane to measure from",
        )
    ]


def test_a_shaft_s_end_cap_is_no_floor() -> None:
    """The shaft's top face closes its cylinder at one end, but it closes a shaft, not a bore."""
    shaft = {
        "locator": {
            "patches": [
                _patch("cylinder", (-50.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
                _patch("plane", (10.0, 5.0, 20.0), (0.0, 0.0, 1.0)),
            ]
        }
    }
    resolved = resolve_features(_shaft(False), SHAFT_FEATURES | {"shaft": shaft}, {"shaft"})
    assert set(resolved) == {"shaft"}


def test_a_location_whose_plane_only_another_face_s_edge_covers_in_a_view_of_the_whole_part_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A notch x -5 to 5 deep into the front face down to z 8 puts its step's edge over the bore floor's projected
    corner in the front view, and the floor, named as a plane of its own, lies behind 5 mm of material there. With
    no section to trace the floor, no view draws its own edge, so its location from datum A is unsupported, not
    attached to the step's stroke (PR #1537 review r1, P0)."""
    notched = _block() - bd.Pos(0, -8.5, 14) * bd.Box(10, 3, 12)
    monkeypatch.setattr(f"{__name__}._block", lambda cross=False: notched)
    monkeypatch.setattr(
        f"{__name__}.FEATURES", FEATURES | {"bore_floor": _plane_patch((1.0, 1.0, 8.0), (0.0, 0.0, 1.0))}
    )
    table = _table([{"id": "floor_at", "operation": "location", "features": ["bore_floor"]}])
    table["views"] = [table["views"][0], {"id": "front", "kind": "orthographic", "normal_to": "front_face"}]
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "dimension floor_at: location: no view of the sheet draws the edges of bed_face and bore_floor: a "
            "section draws a plane's edge only where its cut meets the plane's own faces, a view of the whole part "
            "only where no material hides it, and the sheet draws no auxiliary view yet",
        )
    ]


@pytest.mark.parametrize(
    ("dimension", "planes"),
    [(STEP_HEIGHT, "bed_face and step_face"), (FLOOR_THICKNESS, "bore.floor and bed_face")],
)
def test_a_location_or_a_floor_thickness_no_view_sees_edge_on_is_unsupported(
    dimension: dict[str, Any], planes: str
) -> None:
    """The top view alone sees every plane face-on: no view holds either dimension, which is unsupported rather
    than unplaced (PR #1537 review r1, P2)."""
    table = _table([dimension])
    table["views"] = table["views"][:1]
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            f"dimension {dimension['id']}: {dimension['operation']}: no view of the sheet draws the edges of "
            f"{planes}: a section draws a plane's edge only where its cut meets the plane's own faces, a view of the "
            "whole part only where no material hides it, and the sheet draws no auxiliary view yet",
        )
    ]


BORE_FIT = Fit("bore", "IF-002", None, 10.0, -0.05, 0.05)


def test_an_interface_bore_sized_only_by_its_length_gets_its_fitted_diameter_added() -> None:
    """The bore's fit follows its diameter, not its length between its ends: a length gives the bore no size, so
    with fit-diameter negotiated the sheet adds the bore's diameter, followed by its fit, and paints the length
    bare (PR #1537 review r1, P0)."""
    table = _table([BORE_DEPTH]) | {"features": {"bore": {"size": "interface"}}}
    sheet = _compose(table, fits=(BORE_FIT,), fit_diameters=True)
    assert checks.check_sheet(sheet) == []
    assert {d.id: d.text for d in sheet.model.dimensions} == {
        "bore_depth": "12",
        "bore_diameter": "\u230010 \u00b10.05",
    }


def test_an_interface_bore_whose_floor_s_thickness_is_its_only_size_gets_its_fitted_diameter_added() -> None:
    """The bore states its size intent, so the thickness from its floor gives the bore no size, as on the lamp's
    head: the sheet adds the bore's diameter, followed by its fit, and paints the thickness bare (PR #1537 review
    r1, P0)."""
    table = _table([FLOOR_THICKNESS]) | {"features": {"bore": {"size": "interface"}}}
    sheet = _compose(table, fits=(BORE_FIT,), fit_diameters=True)
    assert checks.check_sheet(sheet) == []
    assert {d.id: d.text for d in sheet.model.dimensions} == {
        "floor_thickness": "8",
        "bore_diameter": "\u230010 \u00b10.05",
    }


@pytest.mark.parametrize("dimension", [FLOOR_THICKNESS, BORE_DEPTH], ids=["thickness", "length"])
def test_a_size_from_a_fitted_bore_with_no_size_intent_is_unsupported(dimension: dict[str, Any]) -> None:
    """The bore's fit follows its diameter, not a thickness from its floor or its length, and with no size intent
    the sheet adds no diameter to carry it: the fit would be painted nowhere, so the sheet isn't drawn."""
    assert _refusal(_table([dimension]), fits=(BORE_FIT,)) == [
        (
            "drawing.unsupported",
            f"dimension {dimension['id']}: {dimension['operation']}: a fit names bore, whose fit follows its "
            "diameter, not this size, and the table states no size for it, so no diameter carries the fit; give it "
            "a size intent or a diameter",
        )
    ]


def test_a_location_whose_plane_a_pad_a_hair_higher_hides_in_a_view_of_the_whole_part_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pad 5e-5 mm thick on the step face's front 4 mm, across its whole width, rises in front of the rest of the
    step face in the front view: the step face's own corners lie behind the pad, and the pad's top edge is the stroke
    within the attachment tolerance of them. A ray lifted 1e-4 mm off the plane clears the pad and would credit the
    pad's stroke as the step face's edge; the visibility is proven at the corner itself, so the location is
    unsupported (PR #1537 delta review, P0). A like pad at the back keeps the step face's centre, which the frame's
    x axis points toward, on y 0."""
    pad = bd.Box(10, 4, 0.00005)
    padded = _block() + bd.Pos(15, -8, 15.000025) * pad + bd.Pos(15, 8, 15.000025) * pad
    monkeypatch.setattr(f"{__name__}._block", lambda cross=False: padded)
    table = _table([STEP_HEIGHT])
    table["views"] = [table["views"][0], {"id": "front", "kind": "orthographic", "normal_to": "front_face"}]
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "dimension step_height: location: no view of the sheet draws the edges of bed_face and step_face: a "
            "section draws a plane's edge only where its cut meets the plane's own faces, a view of the whole part "
            "only where no material hides it, and the sheet draws no auxiliary view yet",
        )
    ]


def test_a_length_whose_mouth_extension_line_slid_sideways_off_the_outline_s_line_is_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The mouth's painted extension line moved 0.008 sheet mm square to its run, not along it: it still starts
    within the extension gap's tolerance of the outline's far end and lies within the sampled edges' 0.01 mm, but it
    no longer lies on the line it continues, so it leaves no end of the bore's own wall (PR #1537 delta review,
    P0)."""
    extensions = sorted(
        (line.segment for line in _owned(sheet, "bore_depth", Line, "extension")), key=lambda s: s.a.y
    )
    mouth = extensions[0]
    run = (mouth.b - mouth.a).unit()
    by = Point(-run.y, run.x).scaled(0.008)
    moved = Segment(mouth.a + by, mouth.b + by)
    annotations = [
        dataclasses.replace(p, segment=moved)
        if isinstance(p, Line) and p.owner == "bore_depth" and p.segment == mouth
        else p
        for p in sheet.annotations
    ]
    assert [
        (f.code, f.message) for f in checks.reconcile(dataclasses.replace(sheet, annotations=annotations))
    ] == [
        (
            "drawing.characteristic_missing",
            "dimension bore_depth: its painted extension lines don't leave the ends of bore's own wall in a section",
        )
    ]


def test_a_sampled_chord_of_a_curved_edge_on_the_extension_line_serves_as_no_outline(sheet: Sheet) -> None:
    """A shallow arc leaves a wall end along the extension line: its first sampled chord lies on that line, and the
    next turns off it. A chord is no edge of the part, so the reach stops at the wall's end (PR #1537 delta
    review, P0)."""
    (section,) = sheet.sections
    end = Point(-1000.0, -1000.0)
    arc = [end + Point(10.0 * i, 0.0 if i < 2 else 0.01 * (i - 1) ** 2) for i in range(5)]
    chords = tuple(Segment(a, b) for a, b in zip(arc, arc[1:], strict=False))
    view = dataclasses.replace(section.view, visible=(*section.view.visible, *chords))
    assert outline_reach(view, end, Point(1.0, 0.0)) == end


def test_a_thickness_from_a_floor_to_a_face_no_material_joins_it_to_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A relief cut up to z 3 across x -6 to 6 under the floor at z 8 leaves a 5 mm web there; the bed face, on the
    feet either side, still faces away from the floor below it, and the section traces both. But the bore's axis
    runs from the floor through 5 mm of material and then 3 mm of air to the bed face's plane: no material path
    joins the floor to it, so 8 is no thickness of the floor (PR #1537 delta review, P0)."""
    relieved = _block() - bd.Pos(0, 0, 1.5) * bd.Box(12, 20, 3)
    monkeypatch.setattr(f"{__name__}._block", lambda cross=False: relieved)
    assert _refusal(_table([FLOOR_THICKNESS])) == [
        (
            "drawing.unsupported",
            "dimension floor_thickness: thickness: along bore's axis, material doesn't fill the 8 mm from its floor "
            "to bed_face's plane, so no thickness of the floor lies between them",
        )
    ]


def test_a_fit_on_the_plane_a_floor_s_thickness_is_measured_to_follows_the_thickness() -> None:
    """The bore's fit follows the diameter the sheet adds, and a fit on the bed face, the thickness's other plane,
    follows the thickness itself: both fits are painted (PR #1537 delta review, P0)."""
    table = _table([FLOOR_THICKNESS]) | {"features": {"bore": {"size": "interface"}}}
    bed_fit = Fit("bed_face", "IF-003", None, 8.0, -0.1, 0.1)
    sheet = _compose(table, fits=(BORE_FIT, bed_fit), fit_diameters=True)
    assert checks.check_sheet(sheet) == []
    assert {d.id: d.text for d in sheet.model.dimensions} == {
        "floor_thickness": "8 \u00b10.1",
        "bore_diameter": "\u230010 \u00b10.05",
    }


def test_a_location_whose_plane_a_coplanar_foreground_pad_covers_in_a_view_of_the_whole_part_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two pads 2 mm high stand on the step face with a gap between them, their tops coplanar at z 17: the front one,
    at y -9 to -6, runs 0.2 mm (0.4 sheet mm) past the rear one, at y 6 to 9, at each end. In the front view the
    rear pad's top corners project onto the front pad's top edge, which touches the material in front of them only in
    a face, with no volume. A coincident contact is no proof the corner is the rear pad's own, so its location is
    unsupported, not attached to the front pad's stroke (PR #1537 delta review 2, P0)."""
    padded = _block() + bd.Pos(15, 7.5, 16) * bd.Box(6, 3, 2) + bd.Pos(15, -7.5, 16) * bd.Box(6.4, 3, 2)
    monkeypatch.setattr(f"{__name__}._block", lambda cross=False: padded)
    monkeypatch.setattr(
        f"{__name__}.FEATURES", FEATURES | {"rear_top": _plane_patch((15.0, 7.5, 17.0), (0.0, 0.0, 1.0))}
    )
    table = _table([{"id": "rear_at", "operation": "location", "features": ["rear_top"]}])
    table["views"] = [table["views"][0], {"id": "front", "kind": "orthographic", "normal_to": "front_face"}]
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "dimension rear_at: location: no view of the sheet draws the edges of bed_face and rear_top: a "
            "section draws a plane's edge only where its cut meets the plane's own faces, a view of the whole part "
            "only where no material hides it, and the sheet draws no auxiliary view yet",
        )
    ]


def test_a_length_whose_outline_and_extension_line_each_lie_just_within_the_tolerance_is_characteristic_missing(
    sheet: Sheet,
) -> None:
    """The mouth's outline, the top face's trace, moves 0.75 of the model-space tolerance square to the wall end's
    line, and the painted extension line 1.5 of it: each lies within the tolerance of the last, but the extension
    line lies 1.5 times it from the wall end's own line, so it leaves no end of the bore's own wall. The tolerance is
    spent once, from the wall end (PR #1537 delta review 2, P0)."""
    (section,) = sheet.sections
    view = section.view
    exact = 1e-6 * view.scale
    extensions = sorted(
        (line.segment for line in _owned(sheet, "bore_depth", Line, "extension")), key=lambda s: s.a.y
    )
    mouth = extensions[0]
    run = (mouth.b - mouth.a).unit()
    square = Point(-run.y, run.x)
    outline = [
        s
        for s in view.lines
        if all(abs((p - mouth.a).x * square.x + (p - mouth.a).y * square.y) <= exact for p in (s.a, s.b))
    ]
    assert outline  # the top face's trace runs on from the wall's end along the extension line
    along = sorted((p for s in outline for p in (s.a, s.b)), key=lambda p: p.x * run.x + p.y * run.y)
    shifted = Segment(along[0] + square.scaled(0.75 * exact), along[-1] + square.scaled(0.75 * exact))
    lines = (*(s for s in view.lines if s not in outline), shifted)
    sections = [dataclasses.replace(section, view=dataclasses.replace(view, lines=lines))]
    by = square.scaled(1.5 * exact)
    moved = Segment(mouth.a + by, mouth.b + by)
    annotations = [
        dataclasses.replace(p, segment=moved)
        if isinstance(p, Line) and p.owner == "bore_depth" and p.segment == mouth
        else p
        for p in sheet.annotations
    ]
    edited = dataclasses.replace(sheet, annotations=annotations, sections=sections)
    assert [(f.code, f.message) for f in checks.reconcile(edited)] == [
        (
            "drawing.characteristic_missing",
            "dimension bore_depth: its painted extension lines don't leave the ends of bore's own wall in a section",
        )
    ]


def test_a_thickness_from_a_floor_whose_axis_leaves_through_a_boss_under_the_other_plane_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 12 x 12 mm boss stands 3 mm below the bed face, under the bore: material fills the bore's axis from the
    floor at z 8 to the bed face's plane at z 0, but there the axis runs on into the boss, to z -3, and never meets
    the bed face itself, which the boss cuts a hole in. 8 is no thickness of the floor to the bed face (PR #1537 delta
    review 2, P0)."""
    bossed = _block() + bd.Pos(0, 0, -1.5) * bd.Box(12, 12, 3)
    monkeypatch.setattr(f"{__name__}._block", lambda cross=False: bossed)
    assert _refusal(_table([FLOOR_THICKNESS])) == [
        (
            "drawing.unsupported",
            "dimension floor_thickness: thickness: bore's axis meets bed_face's plane off bed_face's own faces, so "
            "no thickness of the floor lies between them",
        )
    ]


def test_the_corners_a_sheet_probes_for_its_planes_edges_are_bounded_before_any_is_probed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The front view sees the record's planes edge-on, and the sheet probes each one's projected corners there, 11
    in all, at each scale it tries. A budget one short refuses the sheet before the views are drawn, so before any
    corner is probed (PR #1537 delta review 2, P2)."""
    table = _table([STEP_HEIGHT])
    table["views"] = [table["views"][0], {"id": "front", "kind": "orthographic", "normal_to": "front_face"}]
    monkeypatch.setattr(detail_draw, "MAX_CORNER_PROBES", 11)
    assert checks.check_sheet(_compose(table)) == []

    def probed(*_: Any) -> bool:
        raise AssertionError("the part was probed")

    monkeypatch.setattr(detail_draw, "MAX_CORNER_PROBES", 10)
    monkeypatch.setattr(bd.Shape, "intersect", probed)
    assert _refusal(table) == [
        (
            "drawing.unsupported",
            "the sheet's plane-edge tests probe 11 corners of the part; a sheet probes 10",
        )
    ]
