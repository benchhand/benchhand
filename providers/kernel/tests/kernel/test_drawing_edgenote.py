# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Rounds and chamfers the general note sizes (design-v8.7 §10 Part sheets; bead bhn-xpml3; ``drawing/edgenote.py``):
the lamp head's rounds and entry chamfers measured on the real part, their note on the sheet, and what the layer
refuses of one."""

from __future__ import annotations

import math
import os
from dataclasses import replace
from typing import Any

import pytest
from benchhand_kernel import adapters

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.drawing.sheet_schema import DrawingSheet  # noqa: E402
from benchhand_kernel.drawing.checks import check_sheet  # noqa: E402
from benchhand_kernel.drawing.edgenote import EDGE_NOTE_OWNER, edge_notes  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point  # noqa: E402
from benchhand_kernel.drawing.primitives import Rect, Text  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, painted_list  # noqa: E402
from test_drawing_frame import C_HEAD, END_VIEW, _entry, _fitted, _shifted, shapes  # noqa: E402, F401
from test_drawing_general import _compose, _patch, _table  # noqa: E402

NOTED = ("knuckle_rounds", "rim_round", "bore_entry_chamfers")
ROUNDS = "Rounded edges where flagged: R1.2, R1.5, per the 3D model"
CHAMFERS = "Broken edges where flagged: 0.4 \u00d7 45\u00b0"
BACK_VIEW: dict[str, Any] = {"id": "back", "kind": "orthographic", "opposite": "side"}
"""The only view that sees the seat's entry chamfer at its far end, so a flag can mark it (PR #1776 review r1)."""
NOTED_HEAD: dict[str, Any] = C_HEAD | {
    "views": [*C_HEAD["views"], BACK_VIEW],
    "features": C_HEAD["features"]
    | {name: {"size": "general", "presentation": "general_note"} for name in NOTED},
}
"""``C_HEAD`` with its knuckle rounds, rim round and bore entry chamfers sized by the general note, and ``BACK_VIEW``."""
MISSING = "drawing.characteristic_missing"


@pytest.fixture(scope="module")
def noted(shapes: dict[str, Any]) -> Sheet:  # noqa: F811
    """About 70 s: the head's sheet through auto, three of its edges in the general note."""
    return _fitted(shapes, "LMP-0004", NOTED_HEAD)


def _note_texts(sheet: Sheet) -> list[str]:
    return [p.text.partition(". ")[2] for p in sheet.annotations if isinstance(p, Text) and p.role == "note"]


def test_the_head_s_rounds_and_chamfers_measure_on_the_part(shapes: dict[str, Any]) -> None:  # noqa: F811
    """Each round's radius and the 45° entry chamfers' leg, as the sheet draws them, grouped by kind and size; a bore
    is a feature of size, never an edge."""
    notes = edge_notes(shapes["LMP-0004"], _entry("LMP-0004"), set(NOTED))
    assert [(n.kind, n.sizes, n.features, n.text) for n in notes] == [
        ("round", ("1.2", "1.5"), ("knuckle_rounds", "rim_round"), ROUNDS),
        ("chamfer", ("0.4",), ("bore_entry_chamfers",), CHAMFERS),
    ]
    with pytest.raises(DrawingRefused) as refusal:
        edge_notes(shapes["LMP-0004"], _entry("LMP-0004"), {"seat"})
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "feature seat: presentation general_note: features.json declares it a bore, not a round or a chamfer; "
            "the general note sizes rounds and chamfers only",
        )
    ]


def test_the_general_note_sizes_each_noted_edge_once_and_no_dimension_of_its_own(noted: Sheet) -> None:
    """The sheet paints each line of the general note once, passes every check, and no dimension names a noted
    edge, which the model note doesn't cover either."""
    assert check_sheet(noted) == []
    texts = _note_texts(noted)
    assert texts.count(ROUNDS) == 1 and texts.count(CHAMFERS) == 1
    assert not any(set(d.features) & set(NOTED) for d in noted.dimensions)
    assert not set(NOTED) & set(noted.model.model_defined)
    DrawingSheet.model_validate(painted_list(noted))


def test_a_general_note_line_dropped_from_the_painted_list_is_missing(noted: Sheet) -> None:
    """The reconciliation holds the sheet to each line: a sheet without the chamfers' line fails, and the flags
    that bound it then mark nothing the sheet states."""
    dropped = [
        p
        for p in noted.annotations
        if not (isinstance(p, Text) and p.owner == EDGE_NOTE_OWNER and p.text.endswith(CHAMFERS))
    ]
    painted = replace(noted, annotations=dropped)
    found = [(f.code, f.message) for f in check_sheet(painted) if f.code == MISSING]
    number = next(
        p.text
        for p in noted.annotations
        if isinstance(p, Text) and p.owner == EDGE_NOTE_OWNER and p.text.endswith(CHAMFERS)
    )
    assert found == [
        *(
            (
                MISSING,
                f"frame edge_flag_{number.partition('. ')[0]}_{flag}: the sheet paints or places a frame the record doesn't ask for",
            )
            for flag in (1, 2)
        ),
        (
            MISSING,
            f"edges: the sheet doesn't paint the general note {ROUNDS!r} and {CHAMFERS!r} as the record's "
            "features state it",
        ),
    ]


def test_a_general_note_on_an_edge_a_dimension_names_is_invalid(shapes: dict[str, Any]) -> None:  # noqa: F811
    """An edge the general note sizes gets no individual dimension, so a table that asks for both is refused before
    anything is drawn."""
    table = NOTED_HEAD | {
        "dimensions": [
            *NOTED_HEAD["dimensions"],
            {"id": "rim_round_radius", "operation": "radius", "features": ["rim_round"]},
        ],
    }
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.table_invalid",
            "feature rim_round: presentation general_note: dimension rim_round_radius names it too; an edge the "
            "general note sizes gets no individual dimension",
        )
    ]


FEATURES_HEAD: dict[str, Any] = NOTED_HEAD | {
    "features": NOTED_HEAD["features"]
    | {
        name: {"profile": "controlled_model", "profile_tolerance_mm": 0.3}
        for name in ("neck_transition", "shade_profile")
    },
    "views": [*NOTED_HEAD["views"], END_VIEW],
    "sheet": {"scale": "auto"},
}
"""One public part for the drawing features of rc.12: ``NOTED_HEAD``'s general note, the head's two profiles under
their own ``profile_tolerance_mm`` (bead bhn-3w8cg, bhn-m5pef), and the sheet and scale ``auto`` picks from the
product's sizes (bead bhn-rhf4e)."""


def test_one_head_sheet_draws_its_own_profiles_and_noted_edges_at_the_largest_scale_on_the_smallest_sheet(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """About 100 s: the features together on the real head, which passes every check. ``auto`` picks the largest
    scale first: with ``END_VIEW`` and ``BACK_VIEW`` the views place every annotation at 1:1, on A2. Each profile frames
    each of its surfaces, and each line of the general note flags each surface it sizes."""
    sheet = _fitted(shapes, "LMP-0004", FEATURES_HEAD)
    assert check_sheet(sheet) == []
    assert (sheet.size, sheet.scale) == ("A2", "1:1")
    texts = _note_texts(sheet)
    assert texts.count(ROUNDS) == 1 and texts.count(CHAMFERS) == 1
    painted = [p.text for p in sheet.annotations if isinstance(p, Text) and p.owner == EDGE_NOTE_OWNER]
    rounds, chamfers = (
        next(t for t in painted if t.endswith(line)).partition(". ")[0] for line in (ROUNDS, CHAMFERS)
    )
    assert [p.owner for p in sheet.model.profiles] == [
        "neck_transition_profile_on_neck_transition",
        "shade_profile_profile_on_shade_profile",
        "shade_profile_profile_on_shade_profile_2",
        "shade_profile_profile_on_shade_profile_3",
    ]
    assert [(f.owner, f.feature) for f in sheet.model.edge_flags] == [
        (f"edge_flag_{number}_{flag}", feature)
        for number, parts in (
            (rounds, ("knuckle_rounds", "knuckle_rounds", "rim_round")),
            (chamfers, ("bore_entry_chamfers",) * 2),
        )
        for flag, feature in enumerate(parts, start=1)
    ]
    DrawingSheet.model_validate(painted_list(sheet))


HALF = math.sqrt(0.5)


def _cone(bottom: float, top: float, height: float, z: float) -> Any:
    return bd.Pos(0, 0, z) * bd.Cone(bottom, top, height)


def _bevel() -> Any:
    """A block whose top face leans 45° to each of two sloped faces that meet at 60° to each other, not square."""
    block = bd.Box(40, 40, 40)
    for normal in (bd.Vector(0.5, -0.5, HALF), bd.Vector(0.5, 0.5, HALF)):
        block = block.split(bd.Plane(origin=normal * 10, z_dir=normal), keep=bd.Keep.BOTTOM)
    return block.split(bd.Plane(origin=(0, 0, 12), z_dir=(0, 0, 1)), keep=bd.Keep.BOTTOM)


EDGE_PARTS: dict[str, tuple[Any, dict[str, Any]]] = {
    "countersink": (
        bd.Box(40, 30, 10) - bd.Cylinder(3, 10) - _cone(3, 5, 2, 4),
        {"support_type": "cone", "point_mm": [4.0, 0.0, 4.0], "normal": [-HALF, 0.0, HALF]},
    ),
    "taper": (
        bd.Pos(0, 0, 5) * bd.Cylinder(10, 10) + _cone(10, 5, 5, 12.5) + bd.Pos(0, 0, 20) * bd.Cylinder(5, 10),
        {"support_type": "cone", "point_mm": [7.5, 0.0, 12.5], "normal": [HALF, 0.0, HALF]},
    ),
    "bevel": (
        _bevel(),
        {"support_type": "plane", "point_mm": [-12.206, 0.0, 12.0], "normal": [0.0, 0.0, 1.0]},
    ),
}
"""A 45° countersink, which breaks the square corner of the plate's top and its bore; a 45° taper between two shaft
diameters, which breaks no corner; and a plane at 45° to two faces that meet at 60°. Each is declared a chamfer."""


def _break(part: str) -> list[str]:
    shape, patch = EDGE_PARTS[part]
    entry = {"edge": {"kind": "chamfer", "locator": {"patches": [patch]}}}
    try:
        return [line.text for line in edge_notes(shape, entry, {"edge"})]
    except DrawingRefused as refusal:
        return [f.message for f in refusal.findings]


BREAKS = {
    "countersink": ["Broken edges where flagged: 2 \u00d7 45\u00b0"],
    "taper": [
        "feature edge: a chamfer cone doesn't break the square corner of a plane end and a cylinder wall on its "
        "axis; the general note states 45° breaks of square edges only"
    ],
    "bevel": [
        "feature edge: the two faces a chamfer face breaks meet at 60.0°, not square; the general note states 45° "
        "breaks of square edges only"
    ],
}


@pytest.mark.parametrize("part", list(BREAKS))
def test_only_a_chamfer_that_breaks_a_square_edge_is_a_45_degree_edge_break(part: str) -> None:
    """PR #1776 review r1: a 45° face is a 45° edge break only when it breaks a square corner. The countersink gets
    its line; the taper and the bevel on a 60° corner, each declared a chamfer, are refused by name."""
    assert _break(part) == BREAKS[part]


def _plate() -> Any:
    """``test_drawing_general``'s plate with its top's right edge rounded R0.5 and its left edge R2."""
    plate = bd.Box(40, 30, 10) - bd.Cylinder(4, 10)
    for x, radius in ((20.0, 0.5), (-20.0, 2.0)):
        edges = plate.edges().filter_by(bd.Axis.Y)
        edge = [e for e in edges if abs(e.center().X - x) < 1e-6 and abs(e.center().Z - 5) < 1e-6][0]
        plate = bd.fillet(edge, radius)
    return plate


def _round(x: float, radius: float, sign: float) -> dict[str, Any]:
    """A round's entry, its witness at the middle of its arc."""
    point = [x - sign * radius + sign * radius * HALF, 10.0, 5.0 - radius + radius * HALF]
    patch = {"support_type": "cylinder", "point_mm": point, "normal": [sign * HALF, 0.0, HALF]}
    return {"kind": "round", "locator": {"patches": [patch]}}


TWO_ROUNDS = _plate()
TWO_ROUNDS_FEATURES: dict[str, Any] = {
    "top": _patch("plane", (10.0, 10.0, 5.0), (0.0, 0.0, 1.0)),
    "bottom": _patch("plane", (10.0, 10.0, -5.0), (0.0, 0.0, -1.0)),
    "right": _patch("plane", (20.0, 5.0, 0.0), (1.0, 0.0, 0.0)),
    "bore": _patch("cylinder", (4.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
    "small_round": _round(20.0, 0.5, 1.0),
    "large_round": _round(-20.0, 2.0, -1.0),
}
SMALL_NOTED = _table(
    features={"bore": {"size": "general"}, "small_round": {"size": "general", "presentation": "general_note"}}
)
"""The R0.5 round in the general note; the R2 round is in no note and no dimension."""
SMALL = "Rounded edges where flagged: R0.5"


@pytest.fixture(scope="module")
def two_rounds() -> Sheet:
    return _compose(TWO_ROUNDS, TWO_ROUNDS_FEATURES, SMALL_NOTED)


def _flag_centre(sheet: Sheet, owner: str) -> tuple[float, float]:
    (frame,) = [p for p in sheet.annotations if isinstance(p, Rect) and p.owner == owner]
    return (frame.box.x0 + frame.box.x1) / 2, (frame.box.y0 + frame.box.y1) / 2


def test_the_general_note_binds_its_size_to_the_flagged_round_never_the_unmarked_one(
    two_rounds: Sheet,
) -> None:
    """PR #1776 review r1: the note states R0.5 for the flagged edges only, its flag (its number, 4) by the R0.5
    round; nothing on the sheet credits R0.5 to the R2 round, and a flag moved there, or gone, fails."""
    assert check_sheet(two_rounds) == []
    assert [t for t in _note_texts(two_rounds) if t.startswith("Rounded")] == [SMALL]
    (flag,) = two_rounds.model.edge_flags
    assert (flag.owner, flag.number, flag.feature) == ("edge_flag_4_1", "4", "small_round")
    view = two_rounds.views["plan"]
    small = view.to_sheet(tuple(TWO_ROUNDS_FEATURES["small_round"]["locator"]["patches"][0]["point_mm"]))
    large = view.to_sheet(tuple(TWO_ROUNDS_FEATURES["large_round"]["locator"]["patches"][0]["point_mm"]))
    at = _flag_centre(two_rounds, flag.owner)
    assert math.dist(at, (small.x, small.y)) < math.dist(at, (large.x, large.y))
    off = Point(large.x - 8.0 - at[0], large.y - at[1])  # beside the R2 round, off the part's outline
    moved = [_shifted(p, off) if p.owner == flag.owner else p for p in two_rounds.annotations]
    gone = [p for p in two_rounds.annotations if p.owner != flag.owner]
    where = "feature small_round: its general note's flag 4"
    assert f"{where}: it stands farther than 16 mm from every point of that surface a view sees" in [
        f.message for f in check_sheet(replace(two_rounds, annotations=moved))
    ]
    assert [f.message for f in check_sheet(replace(two_rounds, annotations=gone))] == [
        f"{where}: the sheet paints no one frame holding 4 for it"
    ]


def _refusal(features: dict[str, Any], table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as refusal:
        _compose(TWO_ROUNDS, features, table)
    return [(f.code, f.message) for f in refusal.value.findings]


def test_a_second_locator_on_a_noted_round_s_face_gets_no_dimension() -> None:
    """PR #1776 review r1: the conflict is by resolved face, not by id: a radius on ``alias``, whose witness is the
    R0.5 round's, drawn in a front view that shows its arc, is refused."""
    features = TWO_ROUNDS_FEATURES | {"alias": TWO_ROUNDS_FEATURES["small_round"]}
    table = SMALL_NOTED | {
        "dimensions": [{"id": "alias_radius", "operation": "radius", "features": ["alias"]}]
    }
    assert _refusal(features, table) == [
        (
            "drawing.unsupported",
            "feature small_round: presentation general_note: face 3 of the part's STEP is feature alias's too; an "
            "edge the general note sizes gets no individual dimension",
        )
    ]


def test_a_view_of_a_noted_round_and_a_noted_feature_of_no_edge_kind_are_refused() -> None:
    """PR #1776 review r1: a detail view of a noted round is refused by name before layout, as the sheet resolves
    the round only to measure it; and a feature ``features.json`` declares no round or chamfer is never noted."""
    detail = SMALL_NOTED | {
        "views": [
            *SMALL_NOTED["views"],
            {"id": "d1", "kind": "detail", "feature": "small_round", "scale": "5:1"},
        ]
    }
    assert _refusal(TWO_ROUNDS_FEATURES, detail) == [
        (
            "drawing.table_invalid",
            "feature small_round: presentation general_note: view d1 names it too; the sheet resolves an edge the "
            "general note sizes only to measure it, so no view can be drawn from it",
        )
    ]
    surface = TWO_ROUNDS_FEATURES | {"small_round": TWO_ROUNDS_FEATURES["small_round"] | {"kind": "surface"}}
    assert _refusal(surface, SMALL_NOTED) == [
        (
            "drawing.unsupported",
            "feature small_round: presentation general_note: features.json declares it a surface, not a round or a "
            "chamfer; the general note sizes rounds and chamfers only",
        )
    ]
