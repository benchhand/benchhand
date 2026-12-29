# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The drawing's coordinate frame and the views it plans, kernel-free (design-v8.7 §10 Part sheets; bead
bhn-hdcaj.36, M4.15b). The features are the lamp's, as ``resolve`` finds them on its STEPs (``tests/kernel/
test_drawing_frame.py`` resolves them there): LMP-0001's bed face and bushing seat, with the mount slots' centre at
-x, and LMP-0004's knuckle seating face, seat, cap and cap top."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing
from benchhand_kernel.drawing.findings import DrawingRefused
from benchhand_kernel.drawing.frame import frame_names, resolve_frame
from benchhand_kernel.drawing.intent import refuse_unhonoured
from benchhand_kernel.drawing.plan import Seen, plan_views
from benchhand_kernel.drawing.resolved import MODEL_FRAME, AxisFeature, Feature, Frame, PlaneFeature

BED = PlaneFeature("bed_face", (0.0, 0.0, -1.0), (0.0, 0.0, 0.0), (), (0.0, 0.0, 0.0))
TOP = PlaneFeature("top_face", (0.0, 0.0, 1.0), (0.0, 0.0, 16.0), (), (0.0, 0.0, 16.0))
SIDE = PlaneFeature("side_face", (1.0, 0.0, 0.0), (80.0, 0.0, 8.0), (), (80.0, 0.0, 8.0))
SEAT = AxisFeature("seat", (0.0, 0.0, 21.5), (0.0, 0.0, 1.0), 3.885, ((0.0, 0.0, 21.5), (0.0, 0.0, 29.0)))
SLANT = PlaneFeature("slant", (0.6, 0.0, 0.8), (0.0, 0.0, 0.0), (), (0.0, 0.0, 0.0))
LMP_0001: dict[str, Feature] = {f.id: f for f in (BED, TOP, SIDE, SEAT, SLANT)}
CENTRES = {"boss_top": (0.0, 0.0, 29.5), "mount_slots": (-31.0, 0.0, 3.2), "seat": (0.0, 0.0, 25.25)}

KNUCKLE = PlaneFeature("knuckle_seating_face", (0.0, 1.0, 0.0), (377.7, 3.5, 43.0), (), (377.7, 3.5, 43.0))
SEAT_4 = AxisFeature(
    "seat", (360.0, -3.1, 40.0), (0.0, 1.0, 0.0), 3.885, ((360.0, -3.1, 40.0), (360.0, 2.5, 40.0))
)
CAP = AxisFeature("cap", (430.0, 0.0, 34.0), (0.0, 0.0, 1.0), 17.0, ((430.0, 0.0, 34.0), (430.0, 0.0, 62.0)))
LMP_0004: dict[str, Feature] = {f.id: f for f in (KNUCKLE, SEAT_4, CAP)}
CENTRES_4 = {"cap_top": (426.2, 2.5, 66.0), "knuckle_seating_face": (377.7, 3.5, 43.0)}

BASE: dict[str, Any] = {
    "type": "detail",
    "datum_features": {
        "A": {"feature": "bed_face", "role": "plane"},
        "B": {"feature": "seat", "role": "axis"},
        "C": {"feature": "mount_slots", "role": "clocking_feature"},
    },
    "coordinate_frame": {
        "origin": {"intersection": ["A", "B"]},
        "z": {"normal_to": "A", "toward": "boss_top"},
        "x": {"toward": "C"},
    },
}
"""LMP-0001's datums and frame, verbatim from ``reference/examples/lamp-arm/hw/parts/LMP-0001/part.yaml``."""
HEAD: dict[str, Any] = {
    "type": "detail",
    "datum_features": {
        "A": {"feature": "knuckle_seating_face", "role": "plane"},
        "B": {"feature": "seat", "role": "axis"},
        "C": {"feature": "cap", "role": "axis"},
    },
    "coordinate_frame": {
        "origin": {"intersection": ["A", "B"]},
        "y": {"normal_to": "A"},
        "z": {"parallel_to": "C", "toward": "cap_top"},
    },
}
"""LMP-0004's, from its ``part.yaml``."""


def _table(base: dict[str, Any], **changed: Any) -> ProjectPartDrawing:
    return ProjectPartDrawing.model_validate(base | changed)


def test_two_axes_toward_features_that_aren_t_square_refuse_the_sheet_rather_than_turn_one() -> None:
    """z off the bed, x toward a centre on +x and y toward one on the diagonal: the stated y isn't square to x, so
    the sheet refuses rather than draw y as +y."""
    frame = {
        "origin": {"intersection": ["A", "B"]},
        "z": {"normal_to": "A", "toward": "boss_top"},
        "x": {"toward": "east"},
        "y": {"toward": "north_east"},
    }
    centres = CENTRES | {"east": (10.0, 0.0, 0.0), "north_east": (10.0, 10.0, 0.0)}
    with pytest.raises(DrawingRefused) as refusal:
        resolve_frame(_table(BASE, coordinate_frame=frame), LMP_0001, centres)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        ("drawing.unsupported", "coordinate_frame x and y: the axes aren't square to each other")
    ]


def test_two_axes_toward_features_square_to_each_other_fix_the_frame() -> None:
    frame = {
        "origin": {"intersection": ["A", "B"]},
        "z": {"normal_to": "A", "toward": "boss_top"},
        "x": {"toward": "east"},
        "y": {"toward": "north"},
    }
    centres = CENTRES | {"east": (10.0, 0.0, 3.0), "north": (0.0, 10.0, 5.0)}
    assert resolve_frame(_table(BASE, coordinate_frame=frame), LMP_0001, centres) == Frame(
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    )


def test_the_base_plates_frame_stands_z_off_its_bed_and_x_toward_its_mount_slots() -> None:
    assert resolve_frame(_table(BASE), LMP_0001, CENTRES) == Frame(
        (0.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)
    )


def test_the_head_s_frame_keeps_the_seating_face_s_normal_and_points_z_to_the_cap_top() -> None:
    frame = resolve_frame(_table(HEAD), LMP_0004, CENTRES_4)
    assert frame == Frame((360.0, 3.5, 40.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def test_the_frame_names_its_datums_features_resolved_and_the_targets_it_is_toward_centred() -> None:
    assert frame_names(_table(BASE)) == ({"bed_face", "seat"}, {"boss_top", "mount_slots"})


def test_a_table_without_a_frame_is_drawn_in_the_model_s() -> None:
    assert resolve_frame(_table({"type": "detail"}), {}, {}) is MODEL_FRAME


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        (
            {"origin": {"at": "A"}, "z": {"normal_to": "A"}, "x": {"toward": "C"}},
            "coordinate_frame origin at: the sheet places the origin at an intersection of datums or features only",
        ),
        (
            {"origin": {"intersection": ["A", "top_face"]}, "z": {"normal_to": "A"}, "x": {"toward": "C"}},
            "coordinate_frame origin intersection A, top_face: the sheet intersects a plane with an axis, or three "
            "planes",
        ),
        (
            {"origin": {"intersection": ["A", "B"]}, "z": {"normal_to": "A"}},
            "coordinate_frame states only its z axis; two axes fix the frame",
        ),
        (
            {"origin": {"intersection": ["A", "B"]}, "z": {"parallel_to": "B"}, "x": {"toward": "C"}},
            "coordinate_frame z: parallel_to B needs toward or toward_axis for its sense",
        ),
        (
            {"origin": {"intersection": ["A", "B"]}, "z": {"normal_to": "B"}, "x": {"toward": "C"}},
            "coordinate_frame z: normal_to B is no plane feature",
        ),
        (
            {"origin": {"intersection": ["A", "B"]}, "z": {"normal_to": "A"}, "x": {"normal_to": "slant"}},
            "coordinate_frame x and z: the axes aren't square to each other",
        ),
        (
            {
                "origin": {"intersection": ["A", "B"]},
                "z": {"normal_to": "A"},
                "x": {"normal_to": "side_face", "toward": "B"},
            },
            "coordinate_frame x: what it is toward lies square to it, so it gives the axis no sense",
        ),
        (
            {
                "origin": {"intersection": ["A", "B"]},
                "z": {"normal_to": "A", "toward": "boss_top"},
                "x": {"toward": "B"},
            },
            "coordinate_frame x: what it is toward lies along the frame's other axes, so it fixes no direction",
        ),
        (
            {
                "origin": {"intersection": ["A", "B"]},
                "x": {"normal_to": "side_face"},
                "y": {"toward": "C"},
                "z": {"normal_to": "A"},
            },
            "coordinate_frame y: what it is toward lies along the frame's other axes, so it fixes no direction",
        ),
        (
            {
                "origin": {"intersection": ["A", "B"]},
                "x": {"normal_to": "side_face"},
                "y": {"toward_axis": "B"},
                "z": {"normal_to": "A", "toward": "boss_top"},
            },
            "coordinate_frame y: what it is toward lies along the frame's other axes, so it fixes no direction",
        ),
    ],
    ids=[
        "origin-at",
        "two-planes",
        "one-axis",
        "parallel-without-sense",
        "normal-to-an-axis",
        "not-square",
        "toward-square-to-its-line",
        "toward-along-the-other-axis",
        "toward-along-the-others",
        "toward-axis-through-the-origin",
    ],
)
def test_a_frame_the_table_doesnt_fix_refuses_the_sheet(frame: dict[str, Any], message: str) -> None:
    with pytest.raises(DrawingRefused) as refusal:
        resolve_frame(_table(BASE, coordinate_frame=frame), LMP_0001, CENTRES | {"B": (0.0, 0.0, 25.25)})
    assert [(f.code, f.message) for f in refusal.value.findings] == [("drawing.unsupported", message)]


def test_a_left_handed_frame_refuses_the_sheet() -> None:
    frame = {
        "origin": {"intersection": ["A", "B"]},
        "x": {"normal_to": "side_face"},
        "y": {"toward": "C"},
        "z": {"normal_to": "A", "toward": "boss_top"},
    }
    centres = CENTRES | {"mount_slots": (0.0, -31.0, 3.2)}  # y toward -y: x × y is then -z
    with pytest.raises(DrawingRefused) as refusal:
        resolve_frame(_table(BASE, coordinate_frame=frame), LMP_0001, centres)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        ("drawing.table_invalid", "coordinate_frame x, y and z: the frame is left-handed")
    ]


def _views(*views: dict[str, Any]) -> list[Any]:
    return list(_table({"type": "detail", "views": list(views)}).views or ())


PLAN = {"id": "plan", "kind": "orthographic", "normal_to": "top_face"}
UNDERSIDE = {"id": "underside", "kind": "orthographic", "opposite": "plan"}
DATUMS = {"A": "bed_face", "B": "seat", "C": "mount_slots"}


def test_a_principal_view_along_the_frame_s_z_has_its_y_up_and_the_view_opposite_it_is_mirrored_on_the_right() -> (
    None
):
    frame = resolve_frame(_table(BASE), LMP_0001, CENTRES)
    plans = plan_views(_views(PLAN, UNDERSIDE), LMP_0001, "first_angle", Seen(DATUMS, CENTRES, frame))
    assert [(p.id, p.direction, p.up, p.right, p.beside) for p in plans] == [
        ("plan", (0.0, 0.0, 1.0), (0.0, -1.0, 0.0), (-1.0, 0.0, 0.0), "principal"),
        ("underside", (0.0, 0.0, -1.0), (0.0, -1.0, 0.0), (1.0, 0.0, 0.0), "rear"),
    ]


def test_a_view_along_an_axis_is_seen_from_the_side_it_is_toward() -> None:
    frame = resolve_frame(_table(HEAD), LMP_0004, CENTRES_4)
    views = _views(
        {"id": "plan", "kind": "orthographic", "along_axis": "C", "toward": "cap_top"},
        {"id": "side", "kind": "orthographic", "along_axis": "B", "toward": "knuckle_seating_face"},
    )
    seen = Seen({"A": "knuckle_seating_face", "B": "seat", "C": "cap"}, CENTRES_4, frame)
    plans = plan_views(views, LMP_0004, "first_angle", seen)
    assert [(p.id, p.direction, p.up, p.beside) for p in plans] == [
        ("plan", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), "principal"),
        ("side", (0.0, 1.0, 0.0), (-0.0, -0.0, -1.0), "below"),
    ]


def test_a_view_in_the_model_s_frame_is_planned_as_before() -> None:
    """No frame: the principal keeps the model's +z up, and one along z is still refused."""
    front = {"id": "front", "kind": "orthographic", "normal_to": "side_face"}
    (plan,) = plan_views(_views(front), LMP_0001, "first_angle")
    assert (plan.up, plan.right) == ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0))
    with pytest.raises(DrawingRefused, match="view plan: a principal view along z has no \\+z up"):
        plan_views(_views(PLAN), LMP_0001, "first_angle")


@pytest.mark.parametrize(
    ("views", "message"),
    [
        (
            [{"id": "plan", "kind": "orthographic", "along_axis": "B"}],
            "view plan: along_axis needs toward, the side the view is seen from",
        ),
        (
            [{"id": "plan", "kind": "orthographic", "along_axis": "A", "toward": "boss_top"}],
            "view plan: along_axis A is not an axis feature",
        ),
        (
            [{"id": "plan", "kind": "orthographic", "along_axis": "B", "toward": "rim"}],
            "view plan: toward rim lies square to its axis, so it gives no side",
        ),
        (
            [PLAN, {"id": "under", "kind": "orthographic", "opposite": "back"}],
            "view under: opposite back names no earlier view",
        ),
        (
            [{"id": "slanted", "kind": "orthographic", "normal_to": "slant"}],
            "view slanted: the principal view looks along no axis of the coordinate_frame",
        ),
    ],
    ids=[
        "along-without-toward",
        "along-a-plane",
        "toward-square-to-the-axis",
        "opposite-unknown",
        "principal-off-the-frame",
    ],
)
def test_a_view_whose_direction_the_table_doesnt_fix_refuses_the_sheet(
    views: list[dict[str, Any]], message: str
) -> None:
    frame = resolve_frame(_table(BASE), LMP_0001, CENTRES)
    with pytest.raises(DrawingRefused) as refusal:
        plan_views(
            _views(*views),
            LMP_0001,
            "first_angle",
            Seen(DATUMS, CENTRES | {"rim": (80.0, 0.0, 25.25)}, frame),
        )
    assert [(f.code, f.message) for f in refusal.value.findings] == [("drawing.unsupported", message)]


DEFAULTS = ProjectProductDrawing.model_validate(
    {
        "definition": "model_and_drawing",
        "projection": "first_angle",
        "general_tolerance_policy": "general",
        "standards": {"dimensioning": "ISO 129-1", "tolerancing": "ISO 1101"},
        "default_sheet": {"sizes": ["A3"]},
        "tolerance_policies": {
            "general": {
                "kind": "standard",
                "standard": "ISO 2768-1:1989",
                "class": "m",
                "applies_to": ["fdm"],
            }
        },
    }
)


@pytest.mark.parametrize(
    ("view", "message"),
    [
        (
            {"id": "plan", "kind": "orthographic", "normal_to": "top_face", "opposite": "side"},
            "view plan: normal_to and opposite: a view is seen along one direction",
        ),
        (
            {"id": "plan", "kind": "orthographic", "normal_to": "top_face", "toward": "boss_top"},
            "view plan: toward: the sheet draws views normal_to a plane only",
        ),
    ],
    ids=["two-directions", "toward-without-an-axis"],
)
def test_a_view_that_names_more_than_one_direction_is_refused_before_anything_is_drawn(
    view: dict[str, Any], message: str
) -> None:
    with pytest.raises(DrawingRefused) as refusal:
        refuse_unhonoured(_table({"type": "detail", "views": [view]}), DEFAULTS)
    assert [(f.code, f.message) for f in refusal.value.findings] == [("drawing.unsupported", message)]


def test_along_axis_toward_and_opposite_pass_the_intent_check() -> None:
    views = [
        {"id": "plan", "kind": "orthographic", "along_axis": "C", "toward": "cap_top"},
        {"id": "underside", "kind": "orthographic", "opposite": "plan"},
    ]
    assert refuse_unhonoured(_table({"type": "detail", "views": views}), DEFAULTS) is None
