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
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.extension import EXTENSION_GAP_MM, ON_GEOMETRY_MM  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.fits import Fit  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment  # noqa: E402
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


def _compose(table: dict[str, Any], cross: bool = False, fits: tuple[Fit, ...] = ()) -> Sheet:
    asked = Asked(
        ProjectPartDrawing.model_validate(table), ProjectProductDrawing.model_validate(DEFAULTS), fits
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
            "dimension web: thickness: cross_bore is a bore with no floor at one end of its own, so it gives no "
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
    one size would carry two limits. The bore's own fit, which is its diameter's, follows neither the thickness from
    its floor nor its length."""
    stated = FLOOR_THICKNESS | {"tolerance": {"deviation_mm": [-0.1, 0.1]}}
    assert _refusal(_table([stated]), fits=(Fit("bed_face", "IF-001", None, None, -0.2, 0.2),)) == [
        (
            "drawing.table_invalid",
            "dimension floor_thickness: it states the tolerance \u00b10.1, and a fit on its features states "
            "\u00b10.2, so the sheet would paint two limits for one size",
        )
    ]
    drawn = _compose(
        _table([FLOOR_THICKNESS, BORE_DEPTH]), fits=(Fit("bore", "IF-002", None, 10.0, -0.05, 0.05),)
    )
    assert {d.id: d.text for d in drawn.model.dimensions} == {"floor_thickness": "8", "bore_depth": "12"}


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
