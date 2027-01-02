# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp's reference sheets on the drawing layer (design-v8.7 §10 Part sheets; bead bhn-hdcaj.36, M4.15b): the
coordinate frame, the views ``along_axis`` and ``opposite``, and the axis features of several faces, on LMP-0001's
and LMP-0004's real STEPs. Both are CadQuery parts, and no environment holds both kernels, so the STEPs and their
``features.json`` are committed under ``fixtures/lamp-fdm-cq/`` (its README says how they were built). Each sheet is
composed in process and checked, as ``draw_sheet`` does.

The reference's blocks are copied verbatim from ``reference/examples/lamp-arm/hw/parts/`` without their
``manufacturing``, which ``[drawing]`` doesn't hold (the kernel suite reads no YAML), but for one addition:
LMP-0004's ``cable_entry_depth`` states ``basis = "full_diameter"``, the record intent the lead's ruling D10 gives it
(bead bhn-hdcaj.36, batch D2), since a length between square ends has none to run between. They still ask for what the layer doesn't draw
(``test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks``). The trimmed tables keep each
block's frame and views, and only what the layer draws beside them."""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import os
import shutil
from dataclasses import replace
from pathlib import Path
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
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing import compose as compose_module  # noqa: E402
from benchhand_kernel.drawing import layout as layout_module  # noqa: E402
from benchhand_kernel.drawing.annotations import (  # noqa: E402
    FLAG_REACH_MM,
    annotations_from_record,
    named_features,
    requested_datums,
)
from benchhand_kernel.drawing.checks import check_sheet  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.extension import leaders  # noqa: E402
from benchhand_kernel.drawing.findings import LAYOUT_UNPLACED, DrawingRefused, Finding  # noqa: E402
from benchhand_kernel.drawing.fits import Fit  # noqa: E402
from benchhand_kernel.drawing.general import MODEL_NOTE, with_general_sizes  # noqa: E402
from benchhand_kernel.drawing.geometry import Box, Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.layout import ON_GEOMETRY_MM, _datum_marks, edge_on, tolerance_frame  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Primitive, Rect, Text  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_centres, resolve_features, resolve_whole_axes  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature, PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, painted_list  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402
from benchhand_provider import framing  # noqa: E402
from benchhand_provider.conformance import messages  # noqa: E402
from OCP.BOPAlgo import BOPAlgo_Builder  # noqa: E402
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex  # noqa: E402
from OCP.gp import gp_Pnt  # noqa: E402
from OCP.TopExp import TopExp  # noqa: E402
from provider_driver import provider  # noqa: E402
from test_drawing import TITLE as TITLE_BLOCK  # noqa: E402
from test_drawing import _ref, refusal  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm-cq"
DEFAULTS = ProjectProductDrawing.model_validate(
    {
        "definition": "model_and_drawing",
        "projection": "first_angle",
        "general_tolerance_policy": "fdm_bureau",
        "standards": {"dimensioning": "ISO 129-1:2018", "tolerancing": "ISO 1101:2017"},
        "default_sheet": {"sizes": ["A4", "A3", "A2"]},
        "tolerance_policies": {
            "fdm_bureau": {
                "kind": "limits",
                "linear_mm": 0.2,
                "angular_deg": 1,
                "applies_to": ["fdm"],
                "reference": "FDM bureau capability +/-0.2 mm, +/-1 deg (DR-004)",
            }
        },
    }
)  # the reference's product.yaml drawing defaults that the sheet reads


def _shape(pn: str) -> Any:
    return bd.import_step(str(FIXTURE / f"{pn}.step"))


@pytest.fixture(scope="module")
def shapes() -> dict[str, Any]:
    return {pn: _shape(pn) for pn in ("LMP-0001", "LMP-0004")}


def _entry(pn: str) -> dict[str, Any]:
    return json.loads((FIXTURE / "features.json").read_text(encoding="utf-8"))["parts"][pn]["features"]


def _compose(shapes: dict[str, Any], pn: str, table: dict[str, Any]) -> Sheet:
    title = Title(pn, "Lamp part", "PETG", "As printed", "v0.1.0", "2026-12-28")
    asked = Asked(ProjectPartDrawing.model_validate(table), DEFAULTS)
    return compose(shapes[pn], _entry(pn), asked, title)


END_VIEW: dict[str, Any] = {"id": "end", "kind": "orthographic", "normal_to": "neck_end"}
"""The view ``lamp-fdm-full`` adds to LMP-0004's block (its MAPPING.md): the only one that sees ``shade_profile``'s
cones, the second of its three edge-connected surfaces, so ``form_profile`` frames each (PR #1776 review r1)."""

REFERENCE_BLOCKS: dict[str, dict[str, Any]] = {
    "LMP-0001": {
        "type": "detail",
        "tolerance_policy": "fdm_bureau",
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
        "views": [
            {"id": "plan", "kind": "orthographic", "normal_to": "top_face"},
            {"id": "section_profile", "kind": "section", "through": "B"},
            {"id": "underside", "kind": "orthographic", "opposite": "plan"},
        ],
        "features": {
            "bed_face": {"size": "general"},
            "seat": {"size": "interface"},
            "seat_chamfer": {"size": "general"},
            "boss_top": {"size": "general"},
            "boss_chamfer": {"size": "general"},
            "boss": {"size": "general"},
            "boss_root_round": {"size": "general"},
            "top_face": {"size": "general"},
            "top_round": {"size": "general"},
            "rim": {"size": "general"},
            "bed_chamfer": {"size": "general"},
            "cavity_outer_wall": {"size": "general"},
            "cavity_flanks": {"size": "general"},
            "cavity_roof": {"size": "general"},
            "cavity_inner_wall": {"size": "general"},
            "clip_pocket": {"size": "general"},
            "mount_slots": {"size": "general"},
            "mount_counterbores": {"size": "general"},
            "foot_recesses": {"size": "general"},
            "engraving": {"size": "general"},
        },
        "dimensions": [
            {"id": "cavity_wall_height", "operation": "length", "features": ["cavity_outer_wall"]},
            {"id": "plate_thickness", "operation": "thickness", "features": ["bed_face", "top_face"]},
            {
                "id": "cavity_roof_thickness",
                "operation": "thickness",
                "features": ["top_face", "cavity_roof"],
            },
        ],
        "geometric_tolerances": [
            {
                "id": "seat_perpendicularity",
                "characteristic": "perpendicularity",
                "features": ["seat"],
                "zone_mm": 0.2,
                "diameter_zone": True,
                "datum_frame": ["A"],
            }
        ],
        "edges": {"external": [-0.2, 0.0], "internal": [0.0, 0.2]},
        "surface_texture": {
            "open": "no standard or vendor specification in the record gives an "
            "as-printed PETG roughness; the print bureau's surface "
            "specification is needed (DR-004)"
        },
        "notes": [
            {"kind": "process", "text": "FDM, printed boss-up with datum face A on the build plate."},
            {
                "kind": "finish",
                "text": "As printed, burrs and stringing removed; the bushing seat is drilled or "
                "reamed to its limits after printing.",
            },
            {
                "kind": "general",
                "text": "Engrave the text LMP in FreeCAD TechDraw Osifont Bold, centred on the "
                "stated position.",
                "reference": "engraving",
            },
            {
                "kind": "inspection",
                "text": "Heat-set the LMP-0008 bushing flush with the boss top after drilling (DR-004).",
            },
        ],
        "sheet": {"sizes": ["A3", "A2"], "scale": "auto"},
    },
    "LMP-0004": {
        "type": "detail",
        "tolerance_policy": "fdm_bureau",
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
        "views": [
            {"id": "plan", "kind": "orthographic", "along_axis": "C", "toward": "cap_top"},
            {"id": "section_mid", "kind": "section", "through": "C"},
            {"id": "side", "kind": "orthographic", "along_axis": "B", "toward": "knuckle_seating_face"},
            {"id": "underside", "kind": "orthographic", "opposite": "plan"},
            END_VIEW,
        ],
        "features": {
            "knuckle_seating_face": {"size": "general"},
            "knuckle_far_face": {"size": "general"},
            "knuckle_upper_flat": {"size": "general"},
            "knuckle_lower_flat": {"size": "general"},
            "knuckle_round": {"size": "general"},
            "knuckle_rounds": {"size": "general"},
            "seat": {"size": "interface"},
            "seat_counterbore": {"size": "general"},
            "counterbore_floor": {"size": "general"},
            "bore_entry_chamfers": {"size": "general"},
            "neck_transition": {"profile": "controlled_model"},
            "neck": {"size": "general"},
            "neck_end": {"size": "general"},
            "cable_run": {"size": "general"},
            "cable_entry": {"size": "general"},
            "cable_entry_floor": {"size": "general"},
            "cap": {"size": "general"},
            "cap_roll": {"size": "general"},
            "cap_top": {"size": "general"},
            "cap_inner_wall": {"size": "general"},
            "cap_ceiling": {"size": "general"},
            "socket_boss": {"size": "general"},
            "boss_face": {"size": "general"},
            "insert_hole": {"size": "interface"},
            "grip_flutes": {"size": "general"},
            "flute_lower_ends": {"size": "general"},
            "flute_upper_ends": {"size": "general"},
            "shade_profile": {"profile": "controlled_model"},
            "rim_round": {"size": "general"},
        },
        "dimensions": [
            {
                "id": "counterbore_depth",
                "operation": "location",
                "features": ["counterbore_floor"],
                "tolerance": {"deviation_mm": [0.0, 0.1]},
            },
            {
                "id": "knuckle_width",
                "operation": "location",
                "features": ["knuckle_far_face"],
                "tolerance": {"deviation_mm": [0.0, 0.2]},
            },
            {"id": "cap_inner_depth", "operation": "length", "features": ["cap_inner_wall"]},
            {
                "id": "cable_entry_depth",
                "operation": "length",
                "features": ["cable_entry"],
                "basis": "full_diameter",  # the lead's ruling D10 (batch D2), stated here, not in reference/
            },
            {
                "id": "insert_floor_thickness",
                "operation": "thickness",
                "features": ["insert_hole", "cap_top"],
            },
        ],
        "geometric_tolerances": [
            {
                "id": "seat_perpendicularity",
                "characteristic": "perpendicularity",
                "features": ["seat"],
                "zone_mm": 0.2,
                "diameter_zone": True,
                "datum_frame": ["A"],
            },
            {
                "id": "insert_hole_coaxiality",
                "characteristic": "coaxiality",
                "features": ["insert_hole"],
                "zone_mm": 0.2,
                "diameter_zone": True,
                "datum_frame": ["C"],
            },
            {
                "id": "form_profile",
                "characteristic": "profile_surface",
                "features": ["neck_transition", "shade_profile"],
                "zone_mm": 0.4,
                "datum_frame": ["A", "B", "C"],
            },
        ],
        "edges": {"external": [-0.2, 0.0], "internal": [0.0, 0.2]},
        "surface_texture": {
            "open": "no standard or vendor specification in the record gives an "
            "as-printed PETG roughness; the print bureau's surface "
            "specification is needed (DR-004)"
        },
        "notes": [
            {
                "kind": "process",
                "text": "FDM, printed shade-down; drill or ream the bushing seat and the insert "
                "hole to their limits after printing.",
            },
            {
                "kind": "finish",
                "text": "As printed, burrs and stringing removed; the bushing seat and the insert "
                "hole are post-processed.",
            },
            {
                "kind": "inspection",
                "text": "Heat-set the LMP-0009 bushing with its head in the counterbore, and the "
                "LMP-0010 M10x1-6H insert flush with the boss face (DR-004).",
            },
        ],
        "sheet": {"sizes": ["A3", "A2"], "scale": "auto"},
    },
}
"""The two parts' ``drawing`` blocks of ``reference/examples/lamp-arm/hw/parts/<PN>/part.yaml``, as they stand at
``release.toml``'s ``reference_commit``, without ``manufacturing``, which ``[drawing]`` doesn't hold."""


def test_a_bore_split_into_two_cylinder_faces_is_one_axis(shapes: dict[str, Any]) -> None:
    """LMP-0004's bushing seat: two faces of one ⌀7.77 cylinder along y, from the knuckle to its counterbore."""
    seat = resolve_features(shapes["LMP-0004"], _entry("LMP-0004"), {"seat"})["seat"]
    assert seat == AxisFeature(
        "seat",
        (360.0, -3.1, 40.0),
        (0.0, 1.0, 0.0),
        3.885,
        ((360.0, -3.1, 40.0), (360.0, 2.5, 40.0)),
        face=6,
        faces=(6, 13),
        rims=((360.0, -3.1, 40.0), (360.0, 2.5, 40.0)),
    )


def test_the_seat_s_two_faces_joined_at_a_circle_are_one_whole_wall(shapes: dict[str, Any]) -> None:
    """LMP-0004's seat: face 6 goes once round over y -3.1..0 and face 13 over y 0..2.5, and the two share one edge,
    the whole circle at y = 0. Each face's trims close its own span and the spans meet, so the seat is the whole wall
    of its bore, as a diameter or fit on it needs."""
    part, entry = shapes["LMP-0004"], _entry("LMP-0004")
    seat = resolve_features(part, entry, {"seat"})["seat"]
    assert resolve_whole_axes(part, entry, {"seat"}) == {"seat": seat}


def test_a_blind_bore_is_its_cylinder_with_the_floor_at_its_end(shapes: dict[str, Any]) -> None:
    """LMP-0004's insert hole: its cylinder and its floor, square to the axis at 63.7 mm, the end of the axis. Both
    ends of its wall are whole circles, and its floor is resolved as a plane of its own, for a thickness from it."""
    resolved = resolve_features(shapes["LMP-0004"], _entry("LMP-0004"), {"insert_hole"})
    hole, floor = resolved["insert_hole"], resolved["insert_hole.floor"]
    assert isinstance(floor, PlaneFeature)
    assert (floor.faces, floor.normal, floor.point) == ((117,), (0.0, 0.0, -1.0), (0.0, 0.0, 63.7))
    assert hole == AxisFeature(
        "insert_hole",
        (430.0, 0.0, 50.0),
        (0.0, 0.0, 1.0),
        5.975,
        ((430.0, 0.0, 50.0), (430.0, 0.0, 63.7)),
        face=116,
        faces=(116,),
        rims=((430.0, 0.0, 50.0), (430.0, 0.0, 63.7)),
    )


def test_the_shade_cap_s_two_faces_split_by_a_groove_are_one_shaft_and_the_neck_stays_two(
    shapes: dict[str, Any],
) -> None:
    """LMP-0004's cap: two ⌀34 faces, z 34..49.4 and 50.6..62, with a V groove of two cones between them that only
    ``shade_profile``, a surface, names (D5). Part one refused it; it is one shaft now, though not a whole one: the
    grip flutes and the neck trim its wall. The neck runs buried through the cap's shell, where no face joins its two
    faces and ``cap`` and ``cap_inner_wall`` lie, so it stays two features."""
    part, entry = shapes["LMP-0004"], _entry("LMP-0004")
    assert resolve_features(part, entry, {"cap"})["cap"] == AxisFeature(
        "cap",
        (430.0, 0.0, 34.0),
        (0.0, 0.0, 1.0),
        17.0,
        ((430.0, 0.0, 34.0), (430.0, 0.0, 62.0)),
        face=15,
        faces=(15, 39),
    )
    assert resolve_whole_axes(part, entry, {"cap"}) == {}
    with pytest.raises(DrawingRefused) as refusal:
        resolve_features(part, entry, {"neck"})
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "feature neck: its 2 cylinder faces are not one edge-connected surface, so they are no one bore or "
            "shaft",
        )
    ]


def _patch(
    support: str, point: tuple[float, float, float], normal: tuple[float, float, float]
) -> dict[str, Any]:
    return {"support_type": support, "point_mm": list(point), "normal": list(normal)}


def _unresolved(part: Any, *patches: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as refusal:
        resolve_features(part, {"bore": {"locator": {"patches": list(patches)}}}, {"bore"})
    return [(f.code, f.message) for f in refusal.value.findings]


def test_two_blind_bores_from_opposite_ends_on_one_axis_are_not_one_bore() -> None:
    """A 20 mm block with a ⌀4 x 5 mm blind bore into each end: one axis and one radius, but 10 mm of the block's
    web between them, where a section through the merged bore's centre would cut solid material."""
    block = (
        bd.Box(20, 20, 20) - bd.Pos(0, 0, 7.5) * bd.Cylinder(2, 5) - bd.Pos(0, 0, -7.5) * bd.Cylinder(2, 5)
    )
    walls = (
        _patch("cylinder", (2.0, 0.0, 7.5), (-1.0, 0.0, 0.0)),
        _patch("cylinder", (2.0, 0.0, -7.5), (-1.0, 0.0, 0.0)),
    )
    assert _unresolved(block, *walls) == [
        (
            "drawing.unsupported",
            "feature bore: its 2 cylinder faces are not one edge-connected surface, so they are no one bore or "
            "shaft",
        )
    ]


NOT_ONE_SURFACE = (
    "drawing.unsupported",
    "feature bore: its 2 cylinder faces are not one edge-connected surface, so they are no one bore or shaft",
)


def test_two_bores_with_wide_cavities_round_a_thin_web_are_not_one_bore() -> None:
    """Review r2: radius-2 walls at z -9..-5 and 5..10, radius-3 cavities beside a web 0.1 mm thick at z 0.45..0.55.
    Every sampled point across the gap is void, but the merged centre, z = 0.5, lies in the web."""
    block = bd.Pos(0, 0, 0.5) * bd.Box(20, 20, 19)
    for low, high, radius in ((-9.0, -5.0, 2.0), (-5.0, 0.45, 3.0), (0.55, 5.0, 3.0), (5.0, 10.0, 2.0)):
        block = block - bd.Pos(0, 0, (low + high) / 2) * bd.Cylinder(radius, high - low)
    walls = (
        _patch("cylinder", (2.0, 0.0, -7.0), (-1.0, 0.0, 0.0)),
        _patch("cylinder", (2.0, 0.0, 7.5), (-1.0, 0.0, 0.0)),
    )
    assert _unresolved(block, *walls) == [NOT_ONE_SURFACE]


def test_two_bores_split_by_an_oblique_web_are_not_one_bore() -> None:
    """Review r2: the axial extents of the two walls overlap (z 1.9 and -1.9), so no axial gap exists to sample, yet
    the oblique web |z - x| <= 0.1 separates the bores."""
    web = bd.Rot(0, -45, 0) * bd.Box(40, 40, 0.2 / 2**0.5)  # the slab |z - x| <= 0.1
    block = bd.Box(20, 20, 20) - (bd.Cylinder(2, 20) - web)
    walls = (
        _patch("cylinder", (2.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
        _patch("cylinder", (-2.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
    )
    assert _unresolved(block, *walls) == [NOT_ONE_SURFACE]


def test_a_seam_split_cylinder_is_one_feature() -> None:
    """The control: the two halves of a through-bore's wall share their seam edges, so they are one axis."""
    block = bd.Box(20, 20, 20) - bd.Cylinder(2, 20)
    walls = (
        _patch("cylinder", (2.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
        _patch("cylinder", (-2.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
    )
    bore = resolve_features(block, {"bore": {"locator": {"patches": list(walls)}}}, {"bore"})["bore"]
    assert isinstance(bore, AxisFeature)
    assert bore.radius == 2.0


SHAFT_WALLS = (
    _patch("cylinder", (5.0, 0.0, 5.0), (1.0, 0.0, 0.0)),
    _patch("cylinder", (5.0, 0.0, -5.0), (1.0, 0.0, 0.0)),
)
BORE_WALLS = (
    _patch("cylinder", (2.0, 0.0, 5.0), (-1.0, 0.0, 0.0)),
    _patch("cylinder", (2.0, 0.0, -5.0), (-1.0, 0.0, 0.0)),
)
GROOVE_FLOOR = _patch("cylinder", (4.0, 0.0, 0.0), (1.0, 0.0, 0.0))


def _grooved_shaft() -> Any:
    """A ⌀10 x 20 mm shaft about z with a groove 1 mm wide and 1 mm deep round its middle."""
    return bd.Cylinder(5, 20) - (bd.Cylinder(6, 1) - bd.Cylinder(4, 1))


def _grooved_bore() -> Any:
    """A 20 mm block with a ⌀4 through-bore along z and a ⌀6 groove 1 mm wide inside it, round its middle."""
    return bd.Box(20, 20, 20) - bd.Cylinder(2, 20) - bd.Cylinder(3, 1)


@pytest.mark.parametrize(
    ("part", "walls", "radius"),
    [(_grooved_shaft, SHAFT_WALLS, 5.0), (_grooved_bore, BORE_WALLS, 2.0)],
    ids=["shaft", "bore"],
)
def test_a_cylinder_a_groove_interrupts_is_one_whole_axis(part: Any, walls: Any, radius: float) -> None:
    """D5: the two faces share no edge, but the groove's faces, wholly between them and named by no other feature,
    join them, and the groove only takes material from the shaft or adds void to the bore. Each face goes once round
    between its own ends, so the union is whole and takes the diameter a general size adds."""
    shape, features = part(), {"bore": {"kind": "bore", "locator": {"patches": list(walls)}}}
    bore = resolve_features(shape, features, {"bore"})["bore"]
    assert isinstance(bore, AxisFeature)
    assert (bore.radius, len(bore.faces), bore.ends) == (radius, 2, ((0.0, 0.0, -10.0), (0.0, 0.0, 10.0)))
    assert resolve_whole_axes(shape, features, {"bore"}) == {"bore": bore}


def test_a_sized_feature_in_the_groove_keeps_the_faces_apart_but_a_profile_does_not() -> None:
    """D5: a named bore, shaft or plane face on a face between them is a feature of its own there; a surface that
    only shapes the groove, as LMP-0004's shade profile does, is not."""
    shape = _grooved_shaft()

    def resolved(kind: str) -> Any:
        features = {
            "bore": {"kind": "shaft", "locator": {"patches": list(SHAFT_WALLS)}},
            "groove": {"kind": kind, "locator": {"patches": [GROOVE_FLOOR]}},
        }
        try:
            return resolve_features(shape, features, {"bore"})["bore"]
        except DrawingRefused as refusal:
            return [(f.code, f.message) for f in refusal.findings]

    assert resolved("shaft") == [
        (
            "drawing.unsupported",
            "feature bore: feature groove lies between its cylinder faces, so they are two features",
        )
    ]
    assert isinstance(resolved("surface"), AxisFeature)


def test_a_web_with_an_orifice_across_a_bore_keeps_its_faces_apart() -> None:
    """A web 2 mm thick across a ⌀4 bore, with a ⌀2 hole through it: the hole's wall and the web's faces join the
    bore's two faces, but the web is material within the bore's radius."""
    block = (
        bd.Box(20, 20, 20)
        - bd.Pos(0, 0, 5.5) * bd.Cylinder(2, 9)
        - bd.Pos(0, 0, -5.5) * bd.Cylinder(2, 9)
        - bd.Cylinder(1, 2)
    )
    assert _unresolved(block, *BORE_WALLS) == [
        (
            "drawing.unsupported",
            "feature bore: material of the part lies within its radius between its cylinder faces, so they are no "
            "one bore",
        )
    ]


def test_a_collar_on_a_shaft_keeps_its_faces_apart() -> None:
    """A ⌀14 collar 2 mm long round a ⌀10 shaft: its faces join the shaft's two, but lie beyond the shaft's radius."""
    shaft = bd.Cylinder(5, 20) + bd.Cylinder(7, 2)
    assert _unresolved(shaft, *SHAFT_WALLS) == [
        (
            "drawing.unsupported",
            "feature bore: material of the part lies beyond its radius between its cylinder faces, so they are no "
            "one shaft",
        )
    ]


def _deep_grooved_shaft() -> Any:
    """A ⌀10 x 20 mm shaft about z with a groove 2 mm wide and 1 mm deep round its middle, z -1..1."""
    return bd.Cylinder(5, 20) - (bd.Cylinder(6, 2) - bd.Cylinder(4, 2))


def test_a_peg_from_the_groove_out_past_the_shaft_keeps_its_faces_apart() -> None:
    """PR #1522 review r1: an R0.1 peg from (0, 3.5, 0) along (0, 1, 0.4) leaves the shaft's radius inside the gap
    and the gap's slab beyond it, so no face of the groove's chain shows it and it trims neither run. It is material
    beyond the radius all the same, so the shaft is neither resolved nor whole."""
    peg = bd.Solid.make_cylinder(0.1, 6, bd.Plane(origin=(0, 3.5, 0), z_dir=(0, 1, 0.4)))
    shaft = _deep_grooved_shaft() + peg
    assert _unresolved(shaft, *SHAFT_WALLS) == [
        (
            "drawing.unsupported",
            "feature bore: material of the part lies beyond its radius between its cylinder faces, so they are no "
            "one shaft",
        )
    ]
    assert resolve_whole_axes(shaft, {"bore": {"locator": {"patches": list(SHAFT_WALLS)}}}, {"bore"}) == {}


def test_a_hairline_pin_just_past_the_shaft_s_radius_keeps_its_faces_apart() -> None:
    """PR #1522 delta review: an R0.001 pin from (0, 3.5, 0) along +y ends 0.00015 mm beyond R5. Its material beyond the
    radius is under 5e-10 mm³, which a volume cutoff would have taken for faces that only touch. Any solid the common
    leaves is material, so the shaft is neither resolved nor whole."""
    pin = bd.Solid.make_cylinder(0.001, 1.50015, bd.Plane(origin=(0, 3.5, 0), z_dir=(0, 1, 0)))
    shaft = _deep_grooved_shaft() + pin
    assert _unresolved(shaft, *SHAFT_WALLS) == [
        (
            "drawing.unsupported",
            "feature bore: material of the part lies beyond its radius between its cylinder faces, so they are no "
            "one shaft",
        )
    ]
    assert resolve_whole_axes(shaft, {"bore": {"locator": {"patches": list(SHAFT_WALLS)}}}, {"bore"}) == {}


@pytest.mark.parametrize("kind", [None, "surface", "plane_face"])
def test_a_named_pin_top_in_the_groove_keeps_the_faces_apart_though_no_chain_reaches_it(
    kind: str | None,
) -> None:
    """PR #1522 review r1: an R0.1 pin stands in an R0.25 recess at y 4.5 from z -2.25, below the groove, to its top
    at z 0, inside it. The only face sharing the top's edge is the pin's wall, which runs out of the gap, so no chain
    reaches the top; it still faces the groove's void. Named a plane face, it is a feature between the shaft's faces;
    unnamed, or a surface, it isn't."""
    recess = bd.Solid.make_cylinder(0.25, 2, bd.Plane(origin=(0, 4.5, -2)))
    pin = bd.Solid.make_cylinder(0.1, 2.25, bd.Plane(origin=(0, 4.5, -2.25)))
    shape = _deep_grooved_shaft() - recess + pin
    features: dict[str, Any] = {"bore": {"kind": "shaft", "locator": {"patches": list(SHAFT_WALLS)}}}
    if kind is not None:
        top = _patch("plane", (0.0, 4.5, 0.0), (0.0, 0.0, 1.0))
        features["pin_top"] = {"kind": kind, "locator": {"patches": [top]}}
    if kind == "plane_face":
        with pytest.raises(DrawingRefused) as refusal:
            resolve_features(shape, features, {"bore"})
        assert [(f.code, f.message) for f in refusal.value.findings] == [
            (
                "drawing.unsupported",
                "feature bore: feature pin_top lies between its cylinder faces, so they are two features",
            )
        ]
        return
    bore = resolve_features(shape, features, {"bore"})["bore"]
    assert isinstance(bore, AxisFeature)
    assert (bore.radius, len(bore.faces)) == (5.0, 2)


def test_a_lip_inside_a_bore_s_nominal_radius_keeps_its_faces_apart() -> None:
    """PR #1522 review r1: R2 runs at z -10..-1 and 1..10 joined by an R1.99999925 orifice through the block. The
    lip it leaves is 7.5e-7 mm thick, within the bore's radius across the gap, so the whole nominal sleeve is tested,
    not a core shrunk inside it."""
    block = (
        bd.Box(20, 20, 20)
        - bd.Pos(0, 0, 5.5) * bd.Cylinder(2, 9)
        - bd.Pos(0, 0, -5.5) * bd.Cylinder(2, 9)
        - bd.Cylinder(1.99999925, 20)
    )
    assert _unresolved(block, *BORE_WALLS) == [
        (
            "drawing.unsupported",
            "feature bore: material of the part lies within its radius between its cylinder faces, so they are no "
            "one bore",
        )
    ]


def _stacked(part: Any, radius: float) -> Any:
    """``part`` with its radius-``radius`` cylinder left as two faces, z -10..0 and 0..10, that share the circle at
    z = 0, as two bodies fused without merging their faces leave it."""
    cylinders = [
        face for face in part.faces() if face.geom_type == bd.GeomType.CYLINDER and face.radius == radius
    ]
    assert len(cylinders) == 2  # the case under test, not a cylinder the kernel merged into one face
    return part


def _stacked_shaft() -> Any:
    with bd.SkipClean():
        return _stacked(bd.Pos(0, 0, -5) * bd.Cylinder(5, 10) + bd.Pos(0, 0, 5) * bd.Cylinder(5, 10), 5.0)


def _stacked_bore(*cuts: Any) -> Any:
    """The stacked bore in a 20 mm block, less ``cuts``."""
    bore = bd.Cylinder(2, 20)
    with bd.SkipClean():  # not reentrant, so the cuts are made inside it
        block = (bd.Pos(0, 0, -5) * bd.Box(20, 20, 10) - bore) + (bd.Pos(0, 0, 5) * bd.Box(20, 20, 10) - bore)
        for cut in cuts:
            block = block - cut
        return _stacked(block, 2.0)


@pytest.mark.parametrize(
    ("part", "walls", "radius"),
    [(_stacked_shaft, SHAFT_WALLS, 5.0), (_stacked_bore, BORE_WALLS, 2.0)],
    ids=["shaft", "bore"],
)
def test_two_faces_joined_end_to_end_at_a_whole_circle_are_one_whole_axis(
    part: Any, walls: Any, radius: float
) -> None:
    """Each face goes once round over its own half of the axis, and they share the circle where one ends and the
    other starts, so together they are the whole wall from z -10 to 10."""
    shape, features = part(), {"bore": {"kind": "bore", "locator": {"patches": list(walls)}}}
    bore = resolve_features(shape, features, {"bore"})["bore"]
    assert isinstance(bore, AxisFeature)
    assert (bore.radius, len(bore.faces), bore.ends) == (radius, 2, ((0.0, 0.0, -10.0), (0.0, 0.0, 10.0)))
    assert resolve_whole_axes(shape, features, {"bore"}) == {"bore": bore}


def test_two_faces_joined_at_a_whole_circle_are_not_whole_when_a_cross_hole_trims_one() -> None:
    """The stacked bore with a ⌀2 cross hole along y through its lower face at z = -5: the faces still share the
    circle at z = 0, but the lower face's trims no longer close its span, so the union isn't whole."""
    block = _stacked_bore(bd.Pos(0, 0, -5) * bd.Rot(90, 0, 0) * bd.Cylinder(1, 20))
    features = {"bore": {"kind": "bore", "locator": {"patches": list(BORE_WALLS)}}}
    assert isinstance(resolve_features(block, features, {"bore"})["bore"], AxisFeature)
    assert resolve_whole_axes(block, features, {"bore"}) == {}


def test_a_junction_split_into_two_arcs_is_no_whole_circle() -> None:
    """PR #1528 review r1: the stacked R5 shaft's junction at z = 0 cut at a vertex 5e-7 rad short of the seam, into
    arcs of 2π - 5e-7 and 5e-7 rad that both faces share. Each ring still goes once round at every end, and the
    longer arc is within 1e-6 rad of a turn, but neither shared edge is a closed circle, so the two rings aren't
    joined by one."""
    shape = _stacked_shaft_split_at_the_junction()
    features = {"bore": {"kind": "shaft", "locator": {"patches": list(SHAFT_WALLS)}}}
    junction = [
        edge
        for edge in shape.edges()
        if edge.geom_type == bd.GeomType.CIRCLE
        and abs(edge.center().Z) < 1e-9
        and edge.length < 2 * math.pi * 5
    ]
    assert len(junction) == 2  # the case under test: two shared arcs
    assert not any(
        TopExp.FirstVertex_s(edge.wrapped, True).IsSame(TopExp.LastVertex_s(edge.wrapped, True))
        for edge in junction
    )
    assert isinstance(resolve_features(shape, features, {"bore"})["bore"], AxisFeature)
    assert resolve_whole_axes(shape, features, {"bore"}) == {}


def _stacked_shaft_split_at_the_junction() -> Any:
    """``_stacked_shaft`` with the circle at z = 0 split at a new vertex, 5e-7 rad before its seam: a general fuse
    with the vertex imprints it on the edge both faces share, and changes neither face."""
    shaft = _stacked_shaft()
    angle = 2 * math.pi - 5e-7
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(5 * math.cos(angle), 5 * math.sin(angle), 0.0)).Vertex()
    fuse = BOPAlgo_Builder()
    fuse.AddArgument(shaft.wrapped)
    fuse.AddArgument(vertex)
    fuse.Perform()
    assert not fuse.HasErrors()
    (solid,) = bd.Shape.cast(fuse.Shape()).solids()
    return solid


def test_the_face_round_a_through_hole_s_mouth_is_not_its_floor() -> None:
    """Review r2: the top face shares the bore's rim and is square at its end, but the rim is its inner boundary and
    the bore stays open."""
    block = bd.Box(20, 20, 20) - bd.Cylinder(2, 20)
    mouth = _patch("plane", (5.0, 0.0, 10.0), (0.0, 0.0, 1.0))
    wall = _patch("cylinder", (2.0, 0.0, 0.0), (-1.0, 0.0, 0.0))
    assert _unresolved(block, wall, mouth) == [
        (
            "drawing.unsupported",
            "feature bore: a plane face at the end of its axis isn't bounded by the rim of its cylinder, so it "
            "closes no bore of the feature",
        )
    ]


def _pocketed_block() -> Any:
    """A 40 x 20 x 10 mm block with a ⌀6 blind bore at x = -10 and a 6 mm square pocket at x = +10, both 5 mm deep
    from the top: the bore's floor and the pocket's lie in one plane, z = 0."""
    return bd.Box(40, 20, 10) - bd.Pos(-10, 0, 2.5) * bd.Cylinder(3, 5) - bd.Pos(10, 0, 2.5) * bd.Box(6, 6, 5)


BORE_WALL = _patch("cylinder", (-7.0, 0.0, 2.5), (-1.0, 0.0, 0.0))


def test_a_plane_face_at_a_bore_s_end_height_that_doesn_t_cap_it_is_not_its_floor() -> None:
    """The pocket's floor is square to the bore's axis at its end, 20 mm off it: no floor of the bore."""
    remote = _patch("plane", (10.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    assert _unresolved(_pocketed_block(), BORE_WALL, remote) == [
        (
            "drawing.unsupported",
            "feature bore: a plane face at the end of its axis isn't bounded by the rim of its cylinder, so it "
            "closes no bore of the feature",
        )
    ]


def test_the_floor_that_caps_a_blind_bore_is_its_floor() -> None:
    floor = _patch("plane", (-10.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    bore = resolve_features(
        _pocketed_block(), {"bore": {"locator": {"patches": [BORE_WALL, floor]}}}, {"bore"}
    )
    assert bore["bore"] == AxisFeature(
        "bore",
        (-10.0, 0.0, 0.0),
        (0.0, 0.0, 1.0),
        3.0,
        ((-10.0, 0.0, 0.0), (-10.0, 0.0, 5.0)),
        face=6,
        faces=(6,),
        rims=((-10.0, 0.0, 0.0), (-10.0, 0.0, 5.0)),
    )


def test_cylinder_faces_of_two_bores_are_not_one_axis(shapes: dict[str, Any]) -> None:
    """LMP-0001's mount counterbores: four faces, two at each slot's end, on four axes."""
    with pytest.raises(DrawingRefused) as refusal:
        resolve_features(shapes["LMP-0001"], _entry("LMP-0001"), {"mount_counterbores"})
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "feature mount_counterbores: its 4 cylinder faces don't share one axis and radius",
        )
    ]


def test_a_feature_a_frame_is_toward_is_centred_whatever_its_faces(shapes: dict[str, Any]) -> None:
    """LMP-0001's mount slots, at 120 and 240 degrees, are no plane or axis; their centre lies on -x."""
    ((x, y, _),) = resolve_centres(shapes["LMP-0001"], _entry("LMP-0001"), {"mount_slots"}).values()
    assert x < -25 and abs(y) < 1e-6


BASE_PLATE: dict[str, Any] = {
    "type": "detail",
    "coordinate_frame": {
        "origin": {"intersection": ["bed_face", "seat"]},
        "z": {"normal_to": "bed_face", "toward": "boss_top"},
        "x": {"toward": "mount_slots"},
    },
    "views": [
        {"id": "plan", "kind": "orthographic", "normal_to": "top_face"},
        {"id": "section_profile", "kind": "section", "through": "seat"},
        {"id": "underside", "kind": "orthographic", "opposite": "plan"},
    ],
    "features": {"cavity_inner_wall": {"size": "general"}, "clip_pocket": {"size": "general"}},
    "dimensions": [{"id": "seat_diameter", "operation": "diameter", "features": ["seat"]}],
    "edges": {"external": [-0.2, 0.0], "internal": [0.0, 0.2]},
    "surface_texture": {"open": "no as-printed PETG roughness is specified (DR-004)"},
    "sheet": {"sizes": ["A2"], "scale": "1:1"},  # stated, so the test draws no other scale or size
}
"""LMP-0001's block with its frame and views, its datums B and C named by their features, as the layer draws no axis
or clocking datum yet, the one dimension of the seat's size it places on these views, and two of the block's general
sizes, on whole bores that the sheet adds the diameters of: the cavity's inner wall and the clip pocket."""


def _slot_corners(part: Any) -> list[tuple[float, float]]:
    """The model x and y of each vertex of the faces the mount slots' witnesses lie on."""
    points = [
        bd.Vector(*patch["point_mm"]) for patch in _entry("LMP-0001")["mount_slots"]["locator"]["patches"]
    ]
    held = [face for face in part.faces() if any(face.distance_to(point) < 1e-5 for point in points)]
    return sorted({(v.X, v.Y) for face in held for v in face.vertices()})


def _farthest(view: Any, corners: list[tuple[float, float]], sense: float) -> float:
    """How far the farthest corner lies from the view's drawn visible edges, placed from the seat's drawn circle at
    ``sense`` times its model x across the sheet. The slots are symmetric about the model's y = 0, so either sign of
    y is taken; ``sense`` alone is what mirrors the view."""
    ((seat, _),) = [circle for circle in view.circles if abs(circle[1] - 3.885) < 1e-3]

    def nearest(point: Point) -> float:
        return min(distance_to_segment(point, segment) for segment in view.visible)

    return max(
        min(nearest(Point(seat.x + sense * x, seat.y + side * y)) for side in (1.0, -1.0)) for x, y in corners
    )


@pytest.fixture(scope="module")
def base_plate(shapes: dict[str, Any]) -> Sheet:
    return _compose(shapes, "LMP-0001", BASE_PLATE)


def test_the_base_plate_s_plan_is_seen_down_its_frame_s_z_with_the_mount_slots_on_the_right(
    shapes: dict[str, Any], base_plate: Sheet
) -> None:
    """The frame's x points toward the slots, at -x of the model, so the plan draws them right of the seat and the
    view opposite it, from below, draws them left of it: every corner of the slots lies on an edge the view draws
    there, and the mirrored drawing would miss them by over 10 mm."""
    sheet = base_plate
    assert check_sheet(sheet) == []
    plan, underside = sheet.views["plan"], sheet.views["underside"]
    assert (plan.plan.beside, plan.plan.up, plan.plan.right) == (
        "principal",
        (0.0, -1.0, 0.0),
        (-1.0, 0.0, 0.0),
    )
    assert underside.plan.beside == "rear" and underside.box.x0 > plan.box.x1
    slots = _slot_corners(shapes["LMP-0001"])
    assert _farthest(plan, slots, -1.0) < 0.01 < 10 < _farthest(plan, slots, 1.0)
    assert _farthest(underside, slots, 1.0) < 0.01 < 10 < _farthest(underside, slots, -1.0)
    (section,) = sheet.sections
    assert (section.parent, section.view.plan.direction, section.view.plan.up) == (
        "plan",
        (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0),
    )


def test_the_view_from_the_rear_is_a_valid_painted_list(base_plate: Sheet) -> None:
    """bhn-b3skz: the view ``opposite`` the principal goes beside it at ``rear``, and draw_sheet returns its painted
    list through ``DrawingSheet``, so the contract must hold it."""
    painted = DrawingSheet.model_validate(painted_list(base_plate))
    assert {view.id: view.beside.value for view in painted.views}["underside"] == "rear"


HEAD: dict[str, Any] = {
    "type": "detail",
    "coordinate_frame": {
        "origin": {"intersection": ["knuckle_seating_face", "seat"]},
        "y": {"normal_to": "knuckle_seating_face"},
        "z": {"parallel_to": "cap", "toward": "cap_top"},
    },
    "views": [
        {"id": "plan", "kind": "orthographic", "along_axis": "cap", "toward": "cap_top"},
        {"id": "section_mid", "kind": "section", "through": "cap"},
        {"id": "side", "kind": "orthographic", "along_axis": "seat", "toward": "knuckle_seating_face"},
        {"id": "underside", "kind": "orthographic", "opposite": "plan"},
    ],
    "features": {"seat_counterbore": {"size": "general"}, "socket_boss": {"size": "general"}},
    "dimensions": [
        {
            "id": "knuckle_width",
            "operation": "plane_separation",
            "features": ["knuckle_seating_face", "knuckle_far_face"],
        }
    ],
    "edges": {"external": [-0.2, 0.0], "internal": [0.0, 0.2]},
    "surface_texture": {"open": "no as-printed PETG roughness is specified (DR-004)"},
    "sheet": {"sizes": ["A2"], "scale": "1:1"},  # stated, so the test draws no other scale or size
}
"""LMP-0004's block with its frame and views, datums B and C named by their features. The head's z, its plan and its
section are taken along the cap, as the reference block takes them: a groove splits the cap's two faces, and they are
one shaft (D5). Two of the block's general sizes are kept, on a whole bore and a whole shaft: the
seat's counterbore and the socket boss."""


@pytest.fixture(scope="module")
def head(shapes: dict[str, Any]) -> Sheet:
    """About 9 s, over the 5 s budget: it draws the real housing's four views and its section, which is the case.
    It runs in the kernel suites (``provider-conformance``), never on a pull request."""
    return _compose(shapes, "LMP-0004", HEAD)


def test_the_head_is_seen_along_its_cap_from_the_cap_top_and_along_its_seat_from_the_knuckle(
    head: Sheet,
) -> None:
    sheet = head
    assert check_sheet(sheet) == []
    plans = {name: view.plan for name, view in sheet.views.items()}
    assert {name: (p.direction, p.up, p.beside) for name, p in plans.items()} == {
        "plan": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), "principal"),
        "side": ((0.0, 1.0, 0.0), (-0.0, -0.0, -1.0), "below"),
        "underside": ((-0.0, -0.0, -1.0), (0.0, 1.0, 0.0), "rear"),
    }
    assert sheet.views["side"].box.y0 > sheet.views["plan"].box.y1
    (section,) = sheet.sections
    assert section.parent == "plan"


def _painted_values(sheet: Sheet, owner: str) -> list[str]:
    return [
        p.text for p in sheet.annotations if isinstance(p, Text) and p.role == "value" and p.owner == owner
    ]


@pytest.mark.parametrize(
    ("pn", "added"),
    [
        ("LMP-0001", {"cavity_inner_wall_diameter": "\u230028", "clip_pocket_diameter": "\u230014"}),
        ("LMP-0004", {"seat_counterbore_diameter": "\u230010", "socket_boss_diameter": "\u230025"}),
    ],
)
def test_the_general_sizes_of_the_lamp_s_whole_bores_and_shafts_are_drawn_as_their_diameters(
    base_plate: Sheet, head: Sheet, pn: str, added: dict[str, str]
) -> None:
    """No dimension of the trimmed tables sizes these four features: the sheet adds each one's diameter, paints it on
    the real part, and passes every check."""
    sheet = {"LMP-0001": base_plate, "LMP-0004": head}[pn]
    assert check_sheet(sheet) == []
    assert {d.id: _painted_values(sheet, d.id) for d in sheet.model.dimensions if d.id in added} == {
        name: [text] for name, text in added.items()
    }


SECTION_PLATE: dict[str, Any] = {
    key: copy.deepcopy(REFERENCE_BLOCKS["LMP-0001"][key])
    for key in ("type", "tolerance_policy", "edges", "surface_texture", "sheet")
} | {
    "views": [
        {"id": "plan", "kind": "orthographic", "normal_to": "top_face"},
        {"id": "section_profile", "kind": "section", "through": "seat"},
        {"id": "underside", "kind": "orthographic", "opposite": "plan"},
    ],
    "datum_features": {"A": {"feature": "bed_face", "role": "plane"}},
    "coordinate_frame": {
        "origin": {"intersection": ["A", "seat"]},
        "z": {"normal_to": "A", "toward": "boss_top"},
        "x": {"toward": "mount_slots"},
    },
    "features": {
        name: {"size": "interface" if name == "seat" else "general"}
        for name in ("bed_face", "seat", "boss", "top_face", "rim", "cavity_outer_wall", "cavity_roof")
        + ("cavity_inner_wall", "clip_pocket")
    },
    "dimensions": [
        *(d for d in REFERENCE_BLOCKS["LMP-0001"]["dimensions"] if d["operation"] == "thickness"),
        {"id": "seat_diameter", "operation": "diameter", "features": ["seat"]},
    ],
}
"""LMP-0001's block with its datum A, its two thicknesses and the seat's size as a diameter the table states (batch
A adds it), without what batches B, C, D, H, I and J draw: datums B and C (the seat and the slots stand in for them in
the frame and the section), the frame on the seat, the cavity's wall height, the sizes no dimension gives, and the note's reference."""
SEAT_FIT = Fit("seat", "IF-001", None, 7.77, -0.04, 0.04)  # lamp/interfaces.yaml:12


@pytest.fixture(scope="module")
def section_plate(shapes: dict[str, Any]) -> Sheet:
    """About 35 s: auto scale on A3 tries 1:1 before 1:2 draws; on A2, auto takes 1:1 (bead bhn-rhf4e), so the table
    lists A3 alone. It runs in the kernel suites, never on a pull request."""
    title = Title("LMP-0001", "Lamp part", "PETG", "As printed", "v0.1.0", "2026-12-28")
    table = SECTION_PLATE | {"sheet": {"sizes": ["A3"], "scale": "auto"}}
    asked = Asked(ProjectPartDrawing.model_validate(table), DEFAULTS, (SEAT_FIT,))
    return compose(shapes["LMP-0001"], _entry("LMP-0001"), asked, title)


def test_the_base_plate_s_section_holds_its_thicknesses_datum_a_and_the_seat_s_diameter(
    section_plate: Sheet,
) -> None:
    """Only the section sees the bed, the top face and the cavity roof edge-on, so it holds the two thicknesses and
    datum A, on the planes' own traces. The plan sees the seat's rim under the boss, but its leader finds no room
    there at 1:2, so the seat's diameter goes across its own wall in the section, its value beside the arrows. The
    sheet passes every check."""
    sheet = section_plate
    assert check_sheet(sheet) == []
    assert (sheet.size, sheet.scale) == ("A3", "1:2")
    held = {
        "plate_thickness": ["16"],
        "cavity_roof_thickness": ["4"],
        "seat_diameter": ["\u23007.77 \u00b10.04"],
    }
    assert {d.id: (d.view, _painted_values(sheet, d.id)) for d in sheet.dimensions if d.id in held} == {
        name: ("section_profile", texts) for name, texts in held.items()
    }
    (section,) = sheet.sections
    bed = section.view.trace("bed_face")
    assert bed
    (triangle,) = [p for p in sheet.annotations if isinstance(p, Polygon) and p.owner == "datum_A"]
    base = (triangle.points[0] + triangle.points[1]).scaled(0.5)
    assert min(distance_to_segment(base, s) for s in bed) <= 0.01
    seat = section.view.wall("seat")
    assert len(seat) == 2
    (value,) = [p for p in sheet.annotations if isinstance(p, Text) and p.owner == "seat_diameter"]
    assert value.box.x0 > max(p.x for s in seat for p in (s.a, s.b)) + 3.0  # beyond the arrow


def test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks(shapes: dict[str, Any]) -> None:
    """Verbatim, neither block is refused for its frame or its views any longer, nor for a general size: a whole bore
    or shaft gets its diameter, and every other one is defined by the 3D model under the sheet's one general note
    (batch H(a)), no clocking datum or note's reference either (batches I and J), and no profile (batch G). What is
    left: interface sizes no fit states."""
    left: dict[str, list[str]] = {}
    for pn in ("LMP-0001", "LMP-0004"):
        with pytest.raises(DrawingRefused) as refusal:
            _compose(shapes, pn, REFERENCE_BLOCKS[pn])
        assert {f.code for f in refusal.value.findings} == {"drawing.unsupported"}
        left[pn] = [f.message for f in refusal.value.findings]
        assert not [m for m in left[pn] if "size general" in m], "no general size is refused"
    assert left == {
        "LMP-0001": [
            "feature seat: size interface: no fit interface states an ISO 286 class or limits for it, so the sheet "
            "has no fit to draw",
        ],
        "LMP-0004": [
            "feature seat: size interface: no fit interface states an ISO 286 class or limits for it, so the sheet "
            "has no fit to draw",
            "feature insert_hole: size interface: no fit interface states an ISO 286 class or limits for it, so the "
            "sheet has no fit to draw",
        ],
    }


MODEL_DEFINED = {
    "LMP-0001": [
        "bed_chamfer",
        "boss_chamfer",
        "boss_root_round",
        "boss_top",
        "cavity_flanks",
        "engraving",
        "foot_recesses",
        "mount_counterbores",
        "mount_slots",
        "seat_chamfer",
        "top_round",
    ],
    "LMP-0004": [
        "bore_entry_chamfers",
        "boss_face",
        "cable_entry_floor",
        "cable_run",
        "cap_ceiling",
        "cap_roll",
        "counterbore_floor",
        "flute_lower_ends",
        "flute_upper_ends",
        "grip_flutes",
        "knuckle_lower_flat",
        "knuckle_round",
        "knuckle_rounds",
        "knuckle_upper_flat",
        "neck_end",
        "rim_round",
    ],
}
"""The general sizes of the reference blocks that are no whole bore or shaft and no dimension of the trimmed tables
sizes (lead's inventory of bhn-hdcaj.36, D1). LMP-0004's seating and far faces are sized by the trimmed table's
width, and its cap and neck are the E batch's axes, so none is among them."""


def _with_model_defined(table: dict[str, Any], pn: str) -> dict[str, Any]:
    """``table`` with the block's general sizes no dimension of it gives, as the reference block has them."""
    general = {name: {"size": "general"} for name in MODEL_DEFINED[pn]}
    return table | {"features": table["features"] | general}


@pytest.mark.parametrize(
    ("pn", "table"), [("LMP-0001", BASE_PLATE), ("LMP-0004", HEAD)], ids=["LMP-0001", "LMP-0004"]
)
def test_the_lamp_s_general_sizes_on_no_whole_axis_are_covered_by_one_model_note(
    shapes: dict[str, Any], pn: str, table: dict[str, Any]
) -> None:
    """The trimmed tables with the block's remaining general sizes put back on the real parts: each is defined by the
    model, none is drawn as a dimension or reconciled, the whole bores and shafts keep their diameters, and the sheet
    paints the one general note once, in its notes, and passes every check."""
    sheet = _compose(shapes, pn, _with_model_defined(table, pn))
    plain = _compose(shapes, pn, table)
    assert check_sheet(sheet) == []
    assert sheet.model.model_defined == tuple(MODEL_DEFINED[pn])
    assert [d.id for d in sheet.model.dimensions] == [d.id for d in plain.model.dimensions]
    notes = [
        p.text.partition(". ")[2]
        for p in sheet.annotations
        if isinstance(p, Text) and p.role == "note" and p.owner == "model"
    ]
    assert notes == [MODEL_NOTE]
    assert not [p for p in plain.annotations if p.owner == "model"]


LAMP_FITS = {
    "LMP-0001": (Fit("seat", "IF-001", None, 7.77, -0.04, 0.04),),
    "LMP-0004": (
        Fit("seat", "IF-003", None, 7.77, -0.04, 0.04),
        Fit("insert_hole", "IF-005", None, 11.95, -0.05, 0.05, unconfirmed=True),
    ),
}
"""The seat's and the insert hole's fits, with the limits ``lamp/interfaces.yaml`` states for them; IF-005's source
isn't known."""


def _fitted(shapes: dict[str, Any], pn: str, table: dict[str, Any], *, multi_sheet: bool = False) -> Sheet:
    title = Title(pn, "Lamp part", "PETG", "As printed", "v0.1.0", "2026-12-28")
    record = ProjectPartDrawing.model_validate(table)
    asked = Asked(record, DEFAULTS, LAMP_FITS[pn], fit_diameters=True, multi_sheet=multi_sheet)
    return compose(shapes[pn], _entry(pn), asked, title)


def test_the_reference_blocks_with_their_fits_are_refused_for_no_interface_size(
    fitted_lamps: dict[str, _Fitted],
) -> None:
    """With their fits, the verbatim blocks are refused for no interface size that the sheet can carry: LMP-0001's
    seat, LMP-0004's insert hole and LMP-0004's two-face seat, proven one whole wall across its full-circle junction
    (batch B1), are whole bores whose diameters the sheet adds (bead bhn-hdcaj.36, batches A and B1). LMP-0001's
    block draws and passes every check (batch C), and so does LMP-0004's, as ``lamp-fdm-full`` states it, its profiles
    under ``form_profile``'s frames on each of their surfaces (batch G, PR #1776 review r1). IF-006, a fit that states only its clearance, is the core's (bhn-hdcaj.36.3)."""
    for pn in ("LMP-0001", "LMP-0004"):
        assert check_sheet(fitted_lamps[pn].sheet) == [], pn


def test_lmp_0004_s_verbatim_block_is_refused_for_the_shade_s_cones_that_no_view_sees(
    shapes: dict[str, Any],
) -> None:
    """PR #1776 review r1: ``form_profile`` frames each edge-connected surface of ``shade_profile``, and none of the
    verbatim block's views sees the second, its cones, so no leader can indicate it: the block is refused by name
    before layout. ``REFERENCE_BLOCKS`` holds the block as ``lamp-fdm-full`` states it, with ``END_VIEW``."""
    block = REFERENCE_BLOCKS["LMP-0004"]
    verbatim = block | {"views": [view for view in block["views"] if view != END_VIEW]}
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", verbatim)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "tolerance form_profile: no view sees a face of surface 2 of shade_profile, so no leader can end on it",
        )
    ]


def _interface_sized(table: dict[str, Any], feature: str) -> dict[str, Any]:
    """``table`` with no dimension of ``feature``'s size, and ``feature`` an interface size, as the blocks have it."""
    dimensions = [d for d in table.get("dimensions", []) if feature not in d["features"]]
    features = table["features"] | {feature: {"size": "interface"}}
    return {k: v for k, v in (table | {"dimensions": dimensions, "features": features}).items() if v != []}


def test_the_head_s_fitted_insert_hole_is_drawn_as_its_diameter_with_its_unconfirmed_limits(
    shapes: dict[str, Any],
) -> None:
    """The head's trimmed table with no dimension of the insert hole's size: the sheet adds its diameter on the real
    part, follows it with IF-005's limits, drawn as unconfirmed, and passes every check. At 1:1 the plan holds no
    place for the longer callout, so the sheet is drawn at 1:2, as ``auto`` puts the reference block."""
    table = _interface_sized(HEAD, "insert_hole") | {"sheet": {"sizes": ["A2"], "scale": "1:2"}}
    sheet = _fitted(shapes, "LMP-0004", table)
    assert check_sheet(sheet) == []
    assert _painted_values(sheet, "insert_hole_diameter") == ["\u230011.95 \u00b10.05 unconfirmed"]


def test_the_base_plate_s_fitted_seat_gets_its_diameter_with_its_fit(shapes: dict[str, Any]) -> None:
    """LMP-0001's seat with no dimension of its size: the sheet adds ``seat_diameter``, measured on the real part
    and followed by IF-001's limits. Batch F places it across the seat's own wall in the section, so the sheet is
    drawn with it and passes every check (bead bhn-hdcaj.36, batches A and F)."""
    table = ProjectPartDrawing.model_validate(_interface_sized(BASE_PLATE, "seat"))
    shape, entry = shapes["LMP-0001"], _entry("LMP-0001")
    drawing = with_general_sizes(shape, entry, table, {"seat"}, fit_diameters=True)
    features = resolve_features(shape, entry, named_features(drawing))
    annotations = annotations_from_record(drawing, features, LAMP_FITS["LMP-0001"])
    assert [(d.id, d.value, d.fit) for d in annotations.dimensions if d.features == ("seat",)] == [
        ("seat_diameter", pytest.approx(7.77), "\u00b10.04")
    ]
    sheet = _fitted(shapes, "LMP-0001", _interface_sized(BASE_PLATE, "seat"))
    assert check_sheet(sheet) == []
    assert _painted_values(sheet, "seat_diameter") == ["\u23007.77 \u00b10.04"]


LENGTH_PLATE: dict[str, Any] = SECTION_PLATE | {
    "features": {name: spec for name, spec in SECTION_PLATE["features"].items() if name != "seat"},
    "dimensions": copy.deepcopy(REFERENCE_BLOCKS["LMP-0001"]["dimensions"]),
    "sheet": {"sizes": ["A2"], "scale": "1:1"},
}
"""``SECTION_PLATE`` with all three of the block's dimensions, the cavity's wall height among them (batch D), and no
size on the seat, which batch F's case holds."""


def test_the_base_plate_s_cavity_wall_height_is_its_outer_wall_s_length_in_the_section(
    shapes: dict[str, Any],
) -> None:
    """The cavity's outer wall is a whole ⌀100 bore from the bed face to the flanks, each end a whole circle square
    to its axis, so its length is 4. Only the section through the seat's axis proves its wall, so the 4 stands there.
    Its lower extension line leaves the far end of the bed face's outline, which runs on from the wall's end, so no
    painted line lies on the outline. The sheet passes every check (bead bhn-hdcaj.36, batch D)."""
    sheet = _compose(shapes, "LMP-0001", LENGTH_PLATE)
    assert check_sheet(sheet) == []
    held = {"cavity_wall_height": ["4"], "plate_thickness": ["16"], "cavity_roof_thickness": ["4"]}
    assert {d.id: (d.view, _painted_values(sheet, d.id)) for d in sheet.dimensions if d.id in held} == {
        name: ("section_profile", texts) for name, texts in held.items()
    }


D_HEAD: dict[str, Any] = HEAD | {
    "datum_features": {"A": {"feature": "knuckle_seating_face", "role": "plane"}},
    "coordinate_frame": HEAD["coordinate_frame"]
    | {"origin": {"intersection": ["A", "seat"]}, "y": {"normal_to": "A"}},
    "dimensions": [
        d for d in copy.deepcopy(REFERENCE_BLOCKS["LMP-0004"]["dimensions"]) if d["id"] != "cable_entry_depth"
    ],
    "features": HEAD["features"] | {"insert_hole": {"size": "interface"}},
    "sheet": {"sizes": ["A2"], "scale": "1:2"},  # stated, so the test draws no other scale or size
}
"""``HEAD`` with datum A, the block's dimensions but the cable entry's depth, and the block's interface size of the
insert hole (batch D)."""


def test_the_head_s_locations_cap_depth_and_floor_thickness_are_drawn_with_their_tolerances(
    shapes: dict[str, Any],
) -> None:
    """With no datum frame, the counterbore floor and the knuckle's far face are located from datum A, the frame's
    origin plane parallel to them, with their stated tolerances. The cap's inner wall runs 30.231 between its whole
    end circles, and the insert hole's floor lies 2.3 below the cap top. The insert hole's fit is its diameter's, so
    it follows no thickness from its floor: the thickness gives the hole no size, so the sheet adds the hole's
    diameter to carry IF-005's limits. The sheet passes every check (bead bhn-hdcaj.36, batch D; PR #1537 review r1,
    P0)."""
    sheet = _fitted(shapes, "LMP-0004", D_HEAD)
    assert check_sheet(sheet) == []
    painted = {d: _painted_values(sheet, d) for d in ("counterbore_depth", "knuckle_width")}
    painted |= {d: _painted_values(sheet, d) for d in ("cap_inner_depth", "insert_floor_thickness")}
    assert painted == {
        "counterbore_depth": ["1 +0.1/0"],
        "knuckle_width": ["7 +0.2/0"],
        "cap_inner_depth": ["30.231"],
        "insert_floor_thickness": ["2.3"],
    }
    assert _painted_values(sheet, "insert_hole_diameter") == ["\u230011.95 \u00b10.05 unconfirmed"]
    views = {d.id: d.view for d in sheet.dimensions}
    assert {d: views[d] for d in painted} == {
        "counterbore_depth": "plan",
        "knuckle_width": "plan",
        "cap_inner_depth": "section_mid",
        "insert_floor_thickness": "section_mid",  # the side view sees the floor edge-on, but hidden in the cap
    }


def test_the_cable_entry_s_depth_between_ends_no_plane_squares_is_unsupported(shapes: dict[str, Any]) -> None:
    """Without a stated basis, the cable entry's depth runs between square ends. Its wall ends at the neck's curved
    surface below and runs into the cable run above, so no end of it is a whole circle square to its axis: its
    length is no one value, and it stays ``drawing.unsupported``. The sheet never infers the full-diameter basis."""
    table = D_HEAD | {
        "dimensions": [{"id": "cable_entry_depth", "operation": "length", "features": ["cable_entry"]}]
    }
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "dimension cable_entry_depth: length: cable_entry's wall doesn't end in a whole circle square to its "
            "axis at each end, so no one length lies between its ends",
        )
    ]


# Batch B2: an axis datum on a part that isn't turned. Neither lamp part turns about one line, so datum B on the seat
# is proven by the seat alone: a whole bore by its trims, each of its faces about its one axis line.

B_HEAD: dict[str, Any] = D_HEAD | {
    "datum_features": D_HEAD["datum_features"] | {"B": {"feature": "seat", "role": "axis"}},
    "coordinate_frame": D_HEAD["coordinate_frame"] | {"origin": {"intersection": ["A", "B"]}},
    "features": D_HEAD["features"] | {"seat": {"size": "interface"}},
}
"""``D_HEAD`` with the block's datum B on the seat, the frame's origin on A and B, and the seat an interface size, so
the sheet adds its diameter for IF-003's limits and datum B's indicator stands on it."""


def test_the_head_s_datum_b_stands_on_the_seat_s_diameter(shapes: dict[str, Any]) -> None:
    """The head has no turning axis: 107 of its 118 faces don't turn about one line. Its seat's two faces are one
    whole wall (batch B1) about one axis line, so that line is datum B. Its indicator hangs from the shoulder of the
    seat's diameter, and the sheet passes every check, batch D's dimensions with it (bead bhn-hdcaj.36, batch B2)."""
    sheet = _fitted(shapes, "LMP-0004", B_HEAD)
    assert check_sheet(sheet) == []
    assert [(d.label, d.feature, d.role) for d in sheet.model.datums] == [
        ("A", "knuckle_seating_face", "plane"),
        ("B", "seat", "axis"),
    ]
    assert _painted_values(sheet, "seat_diameter") == ["\u23007.77 \u00b10.04"]
    assert _painted_values(sheet, "datum_B") == ["B"]
    assert _painted_values(sheet, "counterbore_depth") == ["1 +0.1/0"]


B_PLATE: dict[str, Any] = BASE_PLATE | {
    "datum_features": {
        "A": {"feature": "bed_face", "role": "plane"},
        "B": {"feature": "seat", "role": "axis"},
    },
    "coordinate_frame": BASE_PLATE["coordinate_frame"] | {"origin": {"intersection": ["A", "B"]}},
}
"""``BASE_PLATE`` with the block's datums A and B, and the frame's origin on them."""


def test_the_base_plate_s_datum_b_stands_on_the_seat_s_diameter(shapes: dict[str, Any]) -> None:
    """The base plate has no turning axis either: 46 of its 74 faces don't turn about one line. Its seat is one whole
    bore, so its axis is datum B, on the seat's diameter, and the sheet passes every check (batch B2)."""
    sheet = _compose(shapes, "LMP-0001", B_PLATE)
    assert check_sheet(sheet) == []
    assert [(d.label, d.role) for d in sheet.model.datums] == [("A", "plane"), ("B", "axis")]
    assert _painted_values(sheet, "datum_B") == ["B"]


# Batch B3: datum C on the cap, whose wall the grip flutes and the neck cut (lead's D13). Batch E's rule holds both of
# its pieces to one axis line and one radius, and each piece goes once round that line somewhere, so it holds one exact
# axis. Batch B4: no view of the block sees the cap's own rim, so the sheet adds the cap's general diameter (D13(b)) and
# draws it across the outline in the section, datum C's triangle in line with its dimension line (ISO 5459).

C_HEAD: dict[str, Any] = B_HEAD | {
    "datum_features": B_HEAD["datum_features"] | {"C": {"feature": "cap", "role": "axis"}},
    "coordinate_frame": B_HEAD["coordinate_frame"] | {"z": {"parallel_to": "C", "toward": "cap_top"}},
    "features": B_HEAD["features"] | {"cap": {"size": "general"}},
}
"""``B_HEAD`` with the block's datum C on the cap, its frame's z parallel to C and the cap's general size, as the
reference block has them."""


@pytest.fixture(scope="module")
def capped(shapes: dict[str, Any]) -> Sheet:
    """LMP-0004 with ``C_HEAD``: datum C on the cap's added diameter, across the outline in the section."""
    return _fitted(shapes, "LMP-0004", C_HEAD)


def _datum_c(sheet: Sheet) -> Polygon:
    (triangle,) = [
        p for p in sheet.annotations if isinstance(p, Polygon) and p.owner == "datum_C" and p.role == "datum"
    ]
    return triangle


def _line_of(sheet: Sheet, owner: str, role: str) -> list[Segment]:
    lines = [p for p in sheet.annotations if isinstance(p, Line)]
    return [p.segment for p in lines if p.owner == owner and p.role == role]


def test_the_head_s_datum_c_stands_in_line_with_the_cap_s_diameter_across_the_section(capped: Sheet) -> None:
    """The cap's two pieces, the neck-cut ring below the groove and the fluted ring above it, each hold a whole circle
    of the one ⌀34 cylinder, and each face turns about its axis line at both ends, so the proof of datum C passes
    before layout (batch B3). No dimension of the table sizes the cap, so the sheet adds its general diameter for the
    datum (D13(b)). The plan's near rim lies under the cap's roll and the underside's under the neck, so it goes across
    the outline in the section, on the cap's own wall there, and datum C's triangle stands on one of its extension lines
    in line with its dimension line, beyond the arrow (batch B4). Datum B keeps its seat's leader, and the sheet passes
    every check."""
    assert check_sheet(capped) == []
    assert "cap_diameter" in capped.model.added and "cap" not in capped.model.model_defined
    views = {d.id: d.view for d in capped.dimensions}
    assert (views["cap_diameter"], _painted_values(capped, "cap_diameter")) == ("section_mid", ["\u230034"])
    assert _painted_values(capped, "datum_C") == ["C"]
    (dim_line,) = _line_of(capped, "cap_diameter", "dimension")
    extensions = _line_of(capped, "cap_diameter", "extension")
    a, b, apex = _datum_c(capped).points
    assert min(((a + b).scaled(0.5) - end).length() for end in (dim_line.a, dim_line.b)) <= 1e-9
    assert any(distance_to_segment(a, e) <= 1e-9 and distance_to_segment(b, e) <= 1e-9 for e in extensions)
    assert _line_of(capped, "cap_diameter", "leader") == []
    assert _painted_values(capped, "datum_B") == ["B"] and _line_of(capped, "seat_diameter", "leader")


def test_the_cap_s_diameter_the_table_states_carries_datum_c_across_the_section(
    shapes: dict[str, Any],
) -> None:
    """A table's own cap diameter, which the sheet doesn't add, goes across the section with datum C the same way."""
    table = C_HEAD | {
        "dimensions": [
            *C_HEAD["dimensions"],
            {"id": "cap_diameter", "operation": "diameter", "features": ["cap"]},
        ]
    }
    sheet = _fitted(shapes, "LMP-0004", table)
    assert check_sheet(sheet) == []
    assert "cap_diameter" not in sheet.model.added
    assert _painted_values(sheet, "datum_C") == ["C"]


def _moved(sheet: Sheet, by: Point) -> Sheet:
    """``sheet`` with all of datum C's indicator moved ``by``."""
    return dataclasses.replace(
        sheet, annotations=[_shifted(p, by) if p.owner == "datum_C" else p for p in sheet.annotations]
    )


def _shifted(p: Any, by: Point) -> Any:
    if isinstance(p, Polygon):
        return dataclasses.replace(p, points=tuple(q + by for q in p.points))
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
    if isinstance(p, Text | Rect):
        box = p.box
        return dataclasses.replace(p, box=Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y))
    raise AssertionError(type(p))


MISSING_C = [("drawing.characteristic_missing", "datum C: the sheet paints no indicator C on cap")]


def _redrawn(sheet: Sheet, target: Point, outward: Point) -> Sheet:
    """``sheet`` with datum C's whole indicator, triangle, stem and frame, drawn again with its base centred on
    ``target`` and its apex toward ``outward``, as the layout draws one."""
    kept = [p for p in sheet.annotations if p.owner != "datum_C"]
    return dataclasses.replace(sheet, annotations=[*kept, *_datum_marks("C", target, outward, 3.0)])


def test_datum_c_slid_along_its_extension_line_off_the_dimension_line_is_characteristic_missing(
    capped: Sheet,
) -> None:
    """Slid 1 mm along its extension line toward the cap's wall, the triangle's base still lies on that line, but
    no longer where the dimension line meets it: it stands in line with no dimension line. So too when only its base
    slides and its apex stays on the dimension line, a triangle leaning off it."""
    a, b, apex = _datum_c(capped).points
    (extension,) = [
        e
        for e in _line_of(capped, "cap_diameter", "extension")
        if distance_to_segment(a, e) <= 1e-9 and distance_to_segment(b, e) <= 1e-9
    ]
    by = (extension.a - extension.b).unit()
    assert all(distance_to_segment(q + by, extension) <= 1e-9 for q in (a, b))
    found = checks.reconcile(_moved(capped, by))
    assert [(f.code, f.message) for f in found] == MISSING_C
    leaning = Polygon((a + by, b + by, apex), True, 0.25, "datum", "datum_C")
    kept = [leaning if p is _datum_c(capped) else p for p in capped.annotations]
    found = checks.reconcile(dataclasses.replace(capped, annotations=kept))
    assert [(f.code, f.message) for f in found] == MISSING_C


def test_datum_c_turned_to_stand_inside_the_dimension_line_over_its_arrow_is_characteristic_missing(
    capped: Sheet,
) -> None:
    """The indicator drawn again pointing in along the dimension line, over the arrow, its stem and frame with it: its
    base stands where it should, but it isn't beyond that end."""
    a, b, apex = _datum_c(capped).points
    middle = (a + b).scaled(0.5)
    found = checks.reconcile(_redrawn(capped, middle, (middle - apex).unit()))
    assert [(f.code, f.message) for f in found] == MISSING_C


def test_a_second_datum_c_triangle_is_characteristic_missing(capped: Sheet) -> None:
    """A copy of datum C's triangle at the dimension line's other end: each datum drawn is on one dimension line, at
    one place, so two are none."""
    (dim_line,) = _line_of(capped, "cap_diameter", "dimension")
    a, b, apex = _datum_c(capped).points
    middle = (a + b).scaled(0.5)
    other = dim_line.a if (middle - dim_line.b).length() <= 1e-9 else dim_line.b
    by = other - middle
    copy_ = Polygon((a + by, b + by, other + (other - (apex + by))), True, 0.25, "datum", "datum_C")
    twice = dataclasses.replace(capped, annotations=[*capped.annotations, copy_])
    assert [(f.code, f.message) for f in checks.reconcile(twice)] == MISSING_C


def test_a_second_datum_c_triangle_off_every_diameter_is_characteristic_missing(capped: Sheet) -> None:
    """A copy of datum C's triangle moved off both diameters, beside the true one: it stands on no dimension line, so
    only one triangle matches one diameter, but the datum paints two triangles, and two are none."""
    a, b, apex = _datum_c(capped).points
    by = Point(40.0, 40.0)
    copy_ = Polygon((a + by, b + by, apex + by), True, 0.25, "datum", "datum_C")
    sizes = [d.id for d in capped.model.dimensions if d.operation == "diameter"]
    assert not any(
        distance_to_segment(q, s) <= 1e-6
        for size in sizes
        for s in [*_line_of(capped, size, "extension"), *_line_of(capped, size, "leader")]
        for q in copy_.points[:2]
    )
    twice = dataclasses.replace(capped, annotations=[*capped.annotations, copy_])
    assert [(f.code, f.message) for f in checks.reconcile(twice)] == MISSING_C


def test_the_cap_s_arrow_turned_out_over_datum_c_is_characteristic_missing(capped: Sheet) -> None:
    """The cap's arrow at datum C's end kept with its tip at C's base but its back corners reflected through the tip:
    it points in from outside the span and lies over C's triangle. Its tip still meets the dimension and extension
    lines and C's apex still runs beyond the line's end, but C no longer stands beyond the arrow (ISO 129-1)."""
    a, b, _ = _datum_c(capped).points
    middle = (a + b).scaled(0.5)
    (arrow,) = [
        p
        for p in capped.annotations
        if isinstance(p, Polygon)
        and p.owner == "cap_diameter"
        and p.role == "arrow"
        and (p.points[0] - middle).length() <= 1e-9
    ]
    tip = arrow.points[0]
    turned = dataclasses.replace(arrow, points=(tip, *(tip + (tip - q) for q in arrow.points[1:])))
    kept = [turned if p is arrow else p for p in capped.annotations]
    found = checks.reconcile(dataclasses.replace(capped, annotations=kept))
    assert [(f.code, f.message) for f in found] == MISSING_C


def test_datum_c_moved_onto_the_seat_s_shoulder_is_characteristic_missing(capped: Sheet) -> None:
    """Datum C's indicator hung from the seat's diameter's shoulder stands on a diameter, but on the seat's, not on
    the cap's: a datum drawn is on its own feature only."""
    (shoulder,) = [s for s in _line_of(capped, "seat_diameter", "leader") if abs(s.a.y - s.b.y) <= 1e-9]
    at = Point((shoulder.a.x + shoulder.b.x) / 2, shoulder.a.y)
    found = checks.reconcile(_redrawn(capped, at, Point(0.0, 1.0)))
    assert [(f.code, f.message) for f in found] == MISSING_C


NO_SECTION_HEAD: dict[str, Any] = C_HEAD | {
    "views": [v for v in C_HEAD["views"] if v["kind"] != "section"],
    "dimensions": [
        d for d in C_HEAD["dimensions"] if d["id"] not in {"cap_inner_depth", "insert_floor_thickness"}
    ],
}
"""``C_HEAD`` without its section and the two sizes only the section holds."""


def test_datum_c_on_an_added_diameter_no_view_draws_is_unsupported_not_unplaced(
    shapes: dict[str, Any],
) -> None:
    """With no section, no view draws the cap's own rim or its wall on both sides of its axis, so the diameter the
    sheet adds for datum C can be drawn nowhere: the datum is refused as one with no diameter to stand on, never as
    an unplaced dimension (lead's D13 revised). A diameter the table states keeps its own refusal."""
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", NO_SECTION_HEAD)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "datum C: role axis: cap has no diameter for its indicator to stand on: no view draws its own rim, and "
            "no section draws its own wall on both sides of its axis for a diameter across the outline",
        )
    ]
    table = NO_SECTION_HEAD | {
        "dimensions": [
            *NO_SECTION_HEAD["dimensions"],
            {"id": "cap_diameter", "operation": "diameter", "features": ["cap"]},
        ]
    }
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.layout_unplaced",
            "dimension cap_diameter: no view draws cap's own rim, so no leader can end on it",
        )
    ]


UNSTOOD_C = [
    (
        "drawing.unsupported",
        "datum C: role axis: cap has no diameter for its indicator to stand on: no placement on its views passes "
        "the overlap lint",
    )
]
"""Where a section draws the cap's wall but no place takes its diameter: the placer's reason stands in the datum's
refusal, which never says no section draws the wall (PR #1667 review r1)."""


def test_datum_c_whose_arrows_stand_outside_the_cap_s_extension_lines_is_unsupported_not_unplaced(
    shapes: dict[str, Any],
) -> None:
    """At 1:5 the cap's ⌀34 spans 6.8 mm across the section, too little for its two arrows between its extension
    lines, so no place stands datum C's triangle beyond an arrow. The section proves the cap's wall, but the diameter
    the sheet added for the datum can be drawn nowhere: the datum is refused as one with no diameter to stand on,
    never as an unplaced dimension (lead's D13 revised)."""
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", C_HEAD | {"sheet": {"sizes": ["A2"], "scale": "1:5"}})
    assert [(f.code, f.message) for f in refusal.value.findings] == UNSTOOD_C


CROWDED_LINEAR = {
    "id": "flute_height",
    "operation": "plane_separation",
    "features": ["flute_upper_ends", "cap_ceiling"],
}
"""A linear dimension no place takes at 1:5 either, whatever datum C's diameter does (review of PR #1819 r1, P1 2)."""


INDEPENDENT = (
    "drawing.layout_unplaced",
    "dimension flute_height: no placement on its views passes the overlap lint",
)


def test_datum_c_s_unplaced_diameter_keeps_an_independent_layout_refusal_beside_it(
    shapes: dict[str, Any],
) -> None:
    """The placer names every annotation it has no place for in one pass. At 1:5, turning datum C's added diameter
    into the datum's drawing.unsupported keeps the unrelated unplaced linear dimension as drawing.layout_unplaced, so
    the host reads a hard refusal, never a waivable all-unsupported one (review of PR #1819 r1, P1 2)."""
    table = C_HEAD | {
        "sheet": {"sizes": ["A2"], "scale": "1:5"},
        "dimensions": [*C_HEAD["dimensions"], CROWDED_LINEAR],
    }
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [*UNSTOOD_C, INDEPENDENT]


def test_auto_keeps_an_independent_layout_refusal_beside_datum_c_s_unplaced_diameter(capped: Sheet) -> None:
    """Auto refuses datum C as unsupported when no scale tried draws its diameter; an annotation the placer left
    unplaced beside it at each scale keeps its drawing.layout_unplaced (review of PR #1819 r1, P1 2)."""
    both = [
        Finding(LAYOUT_UNPLACED, "dimension cap_diameter: no placement on its views passes the overlap lint"),
        Finding(*INDEPENDENT),
    ]
    with pytest.raises(DrawingRefused) as refusal:
        compose_module._refuse_unstood(
            capped.model, {"1:5": None, "1:10": None}, [("1:5", both), ("1:10", both)]
        )
    assert [(f.code, f.message) for f in refusal.value.findings] == [*UNSTOOD_C, INDEPENDENT]


def test_auto_refuses_datum_c_as_unsupported_only_when_no_scale_tried_can_draw_its_diameter(
    capped: Sheet,
) -> None:
    """Auto tries each eligible scale. When at each the placer left the cap's added diameter unplaced, no scale draws
    datum C's diameter, and the datum is refused as unsupported, never as a sheet too small. When another
    annotation was unplaced at one of them, or a scale laid the sheet out but no sheet held it, the sheet stays too
    small."""
    annotations = capped.model
    cap = [
        Finding(LAYOUT_UNPLACED, "dimension cap_diameter: no placement on its views passes the overlap lint")
    ]
    other = [
        Finding(LAYOUT_UNPLACED, "dimension knuckle_width: no placement on its views passes the overlap lint")
    ]
    with pytest.raises(DrawingRefused) as refusal:
        compose_module._refuse_unstood(
            annotations, {"1:5": None, "1:10": None}, [("1:5", cap), ("1:10", cap)]
        )
    assert [(f.code, f.message) for f in refusal.value.findings] == UNSTOOD_C
    compose_module._refuse_unstood(annotations, {"1:5": None, "1:10": None}, [("1:5", cap), ("1:10", other)])
    compose_module._refuse_unstood(annotations, {"1:2": object(), "1:5": None}, [("1:5", cap)])
    compose_module._refuse_unstood(annotations, {}, [])


ENGRAVED = BASE_PLATE | {
    "datum_features": {
        "A": {"feature": "bed_face", "role": "plane"},
        "C": {"feature": "mount_slots", "role": "clocking_feature"},
    },
    "coordinate_frame": BASE_PLATE["coordinate_frame"] | {"x": {"toward": "C"}},
    "features": BASE_PLATE["features"]
    | {"engraving": {"size": "general"}, "mount_slots": {"size": "general"}},
    "notes": [
        {"kind": "process", "text": "FDM, printed boss-up with datum face A on the build plate."},
        {
            "kind": "general",
            "text": "Engrave the text LMP in FreeCAD TechDraw Osifont Bold, centred on the stated position.",
            "reference": "engraving",
        },
    ],
}
"""``BASE_PLATE`` with the reference block's datum C, the mount slots as a clocking feature that the frame's x is
toward, and its note on the engraving (bead bhn-hdcaj.36, batches I and J; rulings D3 (b) and D4)."""


@pytest.fixture(scope="module")
def engraved(shapes: dict[str, Any]) -> Sheet:
    return _compose(shapes, "LMP-0001", ENGRAVED)


def _flag(sheet: Sheet, owner: str) -> tuple[list[Any], list[str]]:
    frames = [p for p in sheet.annotations if p.owner == owner and p.role == "frame"]
    return frames, [p.text for p in sheet.annotations if isinstance(p, Text) and p.owner == owner]


def test_a_clocking_datum_turns_the_frame_and_draws_nothing(engraved: Sheet, base_plate: Sheet) -> None:
    """Ruling D3 (b): datum C on the mount slots gives the frame's x its sense, as the slots themselves do in
    ``BASE_PLATE``, so the plan is the same; it is in no frame, and the sheet paints no indicator for it and passes
    every check, its painted list a valid ``DrawingSheet``."""
    assert check_sheet(engraved) == []
    for view in ("plan", "underside"):
        mine, theirs = engraved.views[view].plan, base_plate.views[view].plan
        assert (mine.direction, mine.up, mine.right) == (theirs.direction, theirs.up, theirs.right)
    assert [d.label for d in engraved.model.datums] == ["A"]
    assert not [p for p in engraved.annotations if p.owner == "datum_C"]
    DrawingSheet.model_validate(painted_list(engraved))


def test_a_note_s_reference_paints_its_number_in_a_flag_by_the_engraving(engraved: Sheet) -> None:
    """Ruling D4: the engraving note is the notes list's third, after "Dimensions in mm." and the process note, and
    its flag repeats 3 in one frame in the plan, the only view that sees the engraving's floors, within reach of a
    floor the plan sees."""
    (flag,) = engraved.model.flags
    assert (flag.note, flag.number, flag.feature, flag.views) == (2, "3", "engraving", ("plan",))
    listed = [p.text for p in engraved.annotations if isinstance(p, Text) and p.owner == "notes"]
    assert listed[2].startswith("3. Engrave the text LMP")
    frames, texts = _flag(engraved, "note_flag_2")
    assert texts == ["3"] and len(frames) == 1
    witnesses = {tuple(p["point_mm"]) for p in _entry("LMP-0001")["engraving"]["locator"]["patches"]}
    assert flag.anchors("plan") and set(flag.anchors("plan")) <= witnesses
    box = frames[0].box
    at = Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    plan = engraved.views["plan"]
    assert min((at - plan.to_sheet(point)).length() for point in flag.anchors("plan")) <= 16.0


def test_the_reconciliation_holds_the_flag_to_its_note_s_number_and_its_feature(engraved: Sheet) -> None:
    """A flag with another number, none, its frame moved off its feature, its number moved out of its frame, or the
    flag lost from both the model and the painted list fails the reconciliation, which reads the flags the record's
    notes ask for (PR #1615 review r1)."""
    far = Point(60.0, 0.0)
    renumbered = [
        replace(p, text="4") if isinstance(p, Text) and p.owner == "note_flag_2" else p
        for p in engraved.annotations
    ]
    unflagged = [p for p in engraved.annotations if p.owner != "note_flag_2"]
    moved = [_shifted(p, far) if p.owner == "note_flag_2" else p for p in engraved.annotations]
    unnumbered = [
        _shifted(p, far) if isinstance(p, Text) and p.owner == "note_flag_2" else p
        for p in engraved.annotations
    ]
    sheets = {
        name: replace(engraved, annotations=painted)
        for name, painted in (
            ("renumbered", renumbered),
            ("unflagged", unflagged),
            ("moved", moved),
            ("unnumbered", unnumbered),
        )
    }
    sheets["lost"] = replace(engraved, annotations=unflagged, model=replace(engraved.model, flags=()))
    found = {
        name: [(f.code, f.message) for f in check_sheet(sheet) if f.message.startswith("note 2: flag")]
        for name, sheet in sheets.items()
    }
    missing = "drawing.characteristic_missing"
    assert found == {
        "renumbered": [(missing, "note 2: flag: the sheet paints no one frame holding 3 for it")],
        "unflagged": [(missing, "note 2: flag: the sheet paints no one frame holding 3 for it")],
        "moved": [
            (missing, "note 2: flag: it stands farther than 16 mm from every point of engraving a view sees")
        ],
        "unnumbered": [(missing, "note 2: flag: its number 3 stands outside its frame")],
        "lost": [
            (missing, "note 2: flag: the annotation model holds no flag 3 by engraving for its reference")
        ],
    }


PADS_FEATURES: dict[str, Any] = {
    "bed_face": {"locator": {"patches": [_patch("plane", (0.0, 0.0, 0.0), (0.0, -1.0, 0.0))]}},
    "plate_top": {"locator": {"patches": [_patch("plane", (55.0, 5.0, 20.0), (0.0, 1.0, 0.0))]}},
    "plate_end": {"locator": {"patches": [_patch("plane", (60.0, 2.5, 0.0), (1.0, 0.0, 0.0))]}},
    "pad_tops": {
        "locator": {
            "patches": [
                _patch("plane", (45.0, 8.0, 0.0), (0.0, 1.0, 0.0)),
                _patch("plane", (-45.0, 8.0, 0.0), (0.0, 1.0, 0.0)),
            ]
        }
    },
}
PADS: dict[str, Any] = {
    "type": "detail",
    "views": [
        {"id": "plan", "kind": "orthographic", "normal_to": "plate_top"},
        {"id": "end", "kind": "orthographic", "normal_to": "plate_end"},
    ],
    "dimensions": [{"id": "plate", "operation": "thickness", "features": ["plate_top", "bed_face"]}],
    "notes": [{"kind": "general", "text": "Mark both pads.", "reference": "pad_tops"}],
    "edges": BASE_PLATE["edges"],
    "surface_texture": BASE_PLATE["surface_texture"],
    "sheet": {"sizes": ["A3"], "scale": "1:1"},
}


def _pads() -> Any:
    """A 120 x 5 x 50 plate standing in the model's x-z plane, with two 10 mm square pads 3 proud of its +y face at
    x = ±45 and a 40 mm square pad between them: the box round the two pads' tops is centred on the middle pad, at
    least 24 mm from either. The plan looks down -y at the pads; the end view sees none of their tops."""
    plate = bd.Pos(0, 2.5, 0) * bd.Box(120, 5, 50)
    pads = [bd.Pos(x, 6.5, 0) * bd.Box(10, 3, 10) for x in (-45, 45)]
    return plate + pads[0] + pads[1] + bd.Pos(0, 6.5, 0) * bd.Box(40, 3, 40)


@pytest.fixture(scope="module")
def pads() -> Sheet:
    title = Title("LMP-0099", "Pads", "PETG", "As printed", "v0.1.0", "2026-12-28")
    return compose(_pads(), PADS_FEATURES, Asked(ProjectPartDrawing.model_validate(PADS), DEFAULTS), title)


def _pad_reach(sheet: Sheet, at: Point) -> float:
    plan = sheet.views["plan"]
    return min((at - plan.to_sheet((x, 8.0, 0.0))).length() for x in (-45.0, 45.0))


def test_a_flag_stands_by_a_face_of_its_feature_not_by_the_centre_of_the_box_round_them(pads: Sheet) -> None:
    """PR #1615 review r1, P0: the note names the two outer pads' tops, whose box's centre is on the middle pad. The
    flag stands within reach of an outer pad's witness, which the plan sees; one moved onto that centre, on the middle
    pad, fails the reconciliation."""
    (frame,), texts = _flag(pads, "note_flag_1")
    assert texts == ["2"] and pads.model.flags[0].views == ("plan",)
    at = Point((frame.box.x0 + frame.box.x1) / 2, (frame.box.y0 + frame.box.y1) / 2)
    assert _pad_reach(pads, at) <= 16.0
    assert [f for f in check_sheet(pads) if f.message.startswith("note 1")] == []
    by = pads.views["plan"].to_sheet((0.0, 8.0, 0.0)) - at
    middle = [_shifted(p, by) if p.owner == "note_flag_1" else p for p in pads.annotations]
    found = [(f.code, f.message) for f in check_sheet(replace(pads, annotations=middle))]
    assert [f for f in found if f[1].startswith("note 1")] == [
        (
            "drawing.characteristic_missing",
            "note 1: flag: it stands farther than 16 mm from every point of pad_tops a view sees",
        )
    ]


CLOCKED_ELSEWHERE = "a clocking_feature datum is coordinate_frame x's toward reference only, with no indicator, so nothing else on the sheet names it"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {"geometric_tolerances": [{"id": "flat", "characteristic": "flatness", "features": ["top_face"], "zone_mm": 0.1, "datum_frame": ["C"]}]},
            f"datum C: geometric_tolerances[flat].datum_frame[0]: {CLOCKED_ELSEWHERE}",
        ),
        (
            {"dimensions": [*ENGRAVED["dimensions"], {"id": "slot_at", "operation": "location", "features": ["top_face"], "datum_frame": ["C"]}]},
            f"datum C: dimensions[slot_at].datum_frame[0]: {CLOCKED_ELSEWHERE}",
        ),
        (
            {"coordinate_frame": BASE_PLATE["coordinate_frame"]},
            "datum C: role clocking_feature: coordinate_frame x isn't toward it, and the sheet takes a clocking datum as the x axis's toward reference only",
        ),
        (
            {"coordinate_frame": {k: v for k, v in BASE_PLATE["coordinate_frame"].items() if k != "x"} | {"y": {"toward": "C"}}},
            f"datum C: coordinate_frame.y.toward: {CLOCKED_ELSEWHERE}",
        ),
        (
            {"notes": [{"kind": "general", "text": "See the slots.", "reference": "C"}]},
            f"datum C: notes[0].reference: {CLOCKED_ELSEWHERE}",
        ),
    ],
    ids=["frame-cites-it", "dimension-cites-it", "no-axis-toward-it", "y-toward-it", "note-refers-to-it"],
)  # fmt: skip
def test_a_clocking_datum_anywhere_but_x_toward_is_refused(
    shapes: dict[str, Any], change: dict[str, Any], expected: str
) -> None:
    """Ruling D3 (b) clocks the frame's x about z: the label C anywhere else, a y toward it included, is refused at
    intent validation, not drawn (PR #1615 review r1)."""
    with pytest.raises(DrawingRefused) as refusal:
        _compose(shapes, "LMP-0001", ENGRAVED | change)
    assert ("drawing.unsupported", expected) in [(f.code, f.message) for f in refusal.value.findings]


def _referring(name: str, **table: Any) -> dict[str, Any]:
    notes = [{"kind": "general", "text": "See the marking.", "reference": name}]
    return ENGRAVED | {"notes": notes} | table


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (
            _referring("no_such_feature"),
            ("drawing.feature_unknown", "note 1: reference no_such_feature: no flag can stand by it: feature no_such_feature: features.json names no such feature of the part"),
        ),
        (
            _referring("foot_recesses", views=[BASE_PLATE["views"][0]]),
            ("drawing.unsupported", "note 1: reference foot_recesses: no view sees a face of it, so no flag can stand by it"),
        ),
    ],
    ids=["unknown-feature", "unseen-feature"],
)  # fmt: skip
def test_a_note_s_reference_no_flag_can_stand_by_is_refused(
    shapes: dict[str, Any], table: dict[str, Any], expected: tuple[str, str]
) -> None:
    """The foot recesses are blind bores from the bed, so the plan, from above, sees none of their faces."""
    with pytest.raises(DrawingRefused) as refusal:
        _compose(shapes, "LMP-0001", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [expected]


# Batch C: a perpendicularity of the seat's axis to datum A and a coaxiality to an axis datum, each frame beneath its
# feature's diameter with its datum letter after its zone (ISO 1101).


def _tolerance(pn: str, name: str) -> dict[str, Any]:
    (tolerance,) = [t for t in REFERENCE_BLOCKS[pn]["geometric_tolerances"] if t["id"] == name]
    return copy.deepcopy(tolerance)


def _frame_on_size(sheet: Sheet, frame: str) -> tuple[str | None, bool, list[str]]:
    (placed,) = [f for f in sheet.frames if f.id == frame]
    return placed.attached_to, placed.of_size, _painted_values(sheet, frame)


def _without_symbol(sheet: Sheet, frame: str) -> list[tuple[str, str]]:
    kept = [p for p in sheet.annotations if not (p.owner == frame and p.role == "symbol")]
    return [(f.code, f.message) for f in check_sheet(dataclasses.replace(sheet, annotations=kept))]


SEAT_PLATE: dict[str, Any] = B_PLATE | {
    "geometric_tolerances": [_tolerance("LMP-0001", "seat_perpendicularity")],
    "sheet": {"sizes": ["A2"], "scale": "1:5"},
}


@pytest.fixture(scope="module")
def seat_plate(shapes: dict[str, Any]) -> Sheet:
    return _compose(shapes, "LMP-0001", SEAT_PLATE)


def test_the_base_plate_s_seat_perpendicularity_goes_with_the_seat_s_diameter(seat_plate: Sheet) -> None:
    """The block's frame: the seat's axis square to datum A, the bed face, within ⌀0.2. It hangs beneath the seat's
    diameter, which datum B's indicator stands on too, and the sheet passes every check. Without its symbol it
    fails them (bead bhn-hdcaj.36, batch C). The diameter carries the frame and the datum on its leader, so the plan
    holds it at 1:5, as auto puts the reference block (Known gaps of docs/phases/m4-15b-b2-axis-datums.md)."""
    sheet = seat_plate
    assert check_sheet(sheet) == []
    assert _frame_on_size(sheet, "seat_perpendicularity") == ("seat_diameter", True, ["⌀0.2", "A"])
    assert _without_symbol(sheet, "seat_perpendicularity") == [
        (
            "drawing.characteristic_missing",
            "tolerance seat_perpendicularity: its frame doesn't paint the perpendicularity symbol",
        )
    ]


def _checked(sheet: Sheet, **changes: Any) -> list[tuple[str, str]]:
    return [(f.code, f.message) for f in check_sheet(dataclasses.replace(sheet, **changes))]


def _record_with(**changes: Any) -> ProjectPartDrawing:
    table = copy.deepcopy(SEAT_PLATE)
    table["geometric_tolerances"][0] |= changes
    return ProjectPartDrawing.model_validate(table)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (
            {"datum_frame": ["B"]},
            "tolerance seat_perpendicularity: the sheet paints no frame reading ⌀0.2 | B",
        ),
        (
            {"characteristic": "coaxiality"},
            "tolerance seat_perpendicularity: its frame doesn't paint the coaxiality symbol",
        ),
    ],
    ids=["datum-letter", "characteristic"],
)
def test_the_seat_frame_is_held_to_the_record_not_the_model_that_painted_it(
    seat_plate: Sheet, changes: dict[str, Any], expected: str
) -> None:
    """The record's tolerance keeps its id and changes its datum letter or its characteristic; the paint, and the
    model that drew it, don't. The reconciliation reads the frame the record asks for, so it rejects the paint."""
    assert _checked(seat_plate, record=_record_with(**changes)) == [
        ("drawing.characteristic_missing", expected)
    ]


def test_a_frame_s_datum_indicator_is_held_to_the_record(seat_plate: Sheet) -> None:
    """Datum A is gone from the model and from the paint, and the record still declares it and its ⌀0.2 | A frame
    still refers to it: the sheet lacks the indicator the frame needs."""
    model = dataclasses.replace(
        seat_plate.model, datums=tuple(d for d in seat_plate.model.datums if d.label != "A")
    )
    annotations = [p for p in seat_plate.annotations if p.owner != "datum_A"]
    assert _checked(seat_plate, model=model, annotations=annotations) == [
        ("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on bed_face")
    ]


def _seat_frame_at(sheet: Sheet, frame_id: str, dx: float, dy: float) -> list[Primitive]:
    """The seat's perpendicularity frame painted again under ``frame_id``, its corner moved by ``dx``, ``dy``."""
    (frame,) = [f for f in sheet.model.frames if f.id == "seat_perpendicularity"]
    (placed,) = [f for f in sheet.frames if f.id == frame.id]
    corner = Point(placed.box.x0 + dx, placed.box.y0 + dy)
    return tolerance_frame(dataclasses.replace(frame, id=frame_id), corner)[1]


def test_a_second_frame_the_record_doesn_t_ask_for_is_rejected(seat_plate: Sheet) -> None:
    """A second complete perpendicularity frame, under a fresh owner, in clear sheet space: one requirement takes
    one frame."""
    extra = _seat_frame_at(seat_plate, "seat_perpendicularity_again", 0.0, -60.0)
    assert _checked(seat_plate, annotations=[*seat_plate.annotations, *extra]) == [
        (
            "drawing.characteristic_missing",
            "frame seat_perpendicularity_again: the sheet paints or places a frame the record doesn't ask for",
        )
    ]


def test_a_frame_with_no_placement_moved_far_below_its_diameter_is_rejected(seat_plate: Sheet) -> None:
    """The frame's placement is gone, and its strokes are painted 40 mm further down at the same x: with no
    placement the attachment check has nothing to hold, so the reconciliation requires the one placement."""
    owner = "seat_perpendicularity"
    kept = [
        p for p in seat_plate.annotations if not (p.owner == owner and p.role in {"frame", "symbol", "value"})
    ]
    moved = _seat_frame_at(seat_plate, owner, 0.0, 40.0)
    frames = [f for f in seat_plate.frames if f.id != owner]
    assert _checked(seat_plate, annotations=[*kept, *moved], frames=frames) == [
        (
            "drawing.characteristic_missing",
            "tolerance seat_perpendicularity: the sheet places 0 frames for it, not one",
        )
    ]


def test_a_perpendicularity_on_a_seat_with_no_drawn_diameter_is_unsupported(shapes: dict[str, Any]) -> None:
    """With no diameter of the seat, the frame has no size dimension to go with, so the sheet is refused, naming
    the frame, and never draws it elsewhere."""
    table = BASE_PLATE | {
        "dimensions": [],
        "datum_features": {"A": {"feature": "bed_face", "role": "plane"}},
        "geometric_tolerances": [_tolerance("LMP-0001", "seat_perpendicularity")],
    }
    with pytest.raises(DrawingRefused) as refusal:
        _compose(shapes, "LMP-0001", {k: v for k, v in table.items() if v != []})
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "tolerance seat_perpendicularity: seat has no diameter for its perpendicularity frame to go with",
        )
    ]


COUNTERBORE_COAXIALITY = {
    "id": "counterbore_coaxiality",
    "characteristic": "coaxiality",
    "features": ["seat_counterbore"],
    "zone_mm": 0.1,
    "diameter_zone": True,
    "datum_frame": ["B"],
}
"""Not in the block: the seat's counterbore held coaxial with datum B, the seat's axis, which the layer draws on the
real head where the block's own coaxiality, to datum C, waits for C's indicator."""


def test_the_head_s_seat_perpendicularity_and_a_coaxiality_to_datum_b_go_with_their_diameters(
    shapes: dict[str, Any],
) -> None:
    """The block's seat perpendicularity to A, and the counterbore's coaxiality to B, the seat's axis, each beneath
    its feature's diameter, on the real head: the sheet passes every check, and without the coaxiality's symbol it
    fails them (batch C)."""
    tolerances = [_tolerance("LMP-0004", "seat_perpendicularity"), COUNTERBORE_COAXIALITY]
    sheet = _fitted(shapes, "LMP-0004", B_HEAD | {"geometric_tolerances": tolerances})
    assert check_sheet(sheet) == []
    assert _frame_on_size(sheet, "seat_perpendicularity") == ("seat_diameter", True, ["⌀0.2", "A"])
    assert _frame_on_size(sheet, "counterbore_coaxiality") == (
        "seat_counterbore_diameter",
        True,
        ["⌀0.1", "B"],
    )
    assert _without_symbol(sheet, "counterbore_coaxiality") == [
        (
            "drawing.characteristic_missing",
            "tolerance counterbore_coaxiality: its frame doesn't paint the coaxiality symbol",
        )
    ]


INSERT_HOLE_HEAD: dict[str, Any] = C_HEAD | {
    "geometric_tolerances": [_tolerance("LMP-0004", "insert_hole_coaxiality")]
}
"""``C_HEAD`` with the block's coaxiality of the insert hole about datum C, the cap's axis."""


def test_the_head_s_insert_hole_coaxiality_goes_with_its_diameter_once_datum_c_stands(
    shapes: dict[str, Any],
) -> None:
    """The block's coaxiality of the insert hole about datum C: C's indicator stands on the cap's diameter across the
    section (B4), and the frame hangs beneath the insert hole's diameter with C after its zone. The sheet passes
    every check."""
    sheet = _fitted(shapes, "LMP-0004", INSERT_HOLE_HEAD)
    assert check_sheet(sheet) == []
    assert _frame_on_size(sheet, "insert_hole_coaxiality") == ("insert_hole_diameter", True, ["⌀0.2", "C"])


def test_the_head_s_insert_hole_coaxiality_is_refused_with_its_datum_where_datum_c_cant_stand(
    shapes: dict[str, Any],
) -> None:
    """At 1:5 datum C's indicator has no diameter to stand on, so the frame that refers to it isn't drawn either,
    and the refusal names both."""
    table = INSERT_HOLE_HEAD | {"sheet": {"sizes": ["A2"], "scale": "1:5"}}
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        *UNSTOOD_C,
        (
            "drawing.unsupported",
            "tolerance insert_hole_coaxiality: datum C isn't drawn, so neither is its frame",
        ),
    ]


def _unplaced(shapes: dict[str, Any], pn: str, table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, pn, table)
    return [(f.code, f.message) for f in refusal.value.findings]


def test_a_refusal_of_a_diameter_no_view_draws_names_the_frame_beneath_it(shapes: dict[str, Any]) -> None:
    """Without the side view, no view draws the seat's own rim, so its stated diameter has no leader to end on. The
    seat's perpendicularity frame hangs beneath that diameter, so the refusal names it beside the dimension."""
    table = D_HEAD | {
        "views": [v for v in D_HEAD["views"] if v["id"] != "side"],
        "features": D_HEAD["features"] | {"seat": {"size": "general"}},
        "dimensions": [
            *D_HEAD["dimensions"],
            {"id": "seat_diameter", "operation": "diameter", "features": ["seat"]},
        ],
        "geometric_tolerances": [_tolerance("LMP-0004", "seat_perpendicularity")],
    }
    assert _unplaced(shapes, "LMP-0004", table) == [
        (
            "drawing.layout_unplaced",
            "dimension seat_diameter: no view draws seat's own rim, so no leader can end on it",
        ),
        (
            "drawing.layout_unplaced",
            "tolerance seat_perpendicularity: its frame is drawn with dimension seat_diameter, which has no place",
        ),
    ]


def test_a_refusal_of_a_diameter_no_place_takes_names_the_frame_beneath_it(shapes: dict[str, Any]) -> None:
    """At 1:1 the plan holds no place for the seat's diameter with its frame and datum letter, so the refusal names
    the dimension and the frame that goes with it."""
    table = SEAT_PLATE | {"sheet": {"sizes": ["A2"], "scale": "1:1"}}
    assert _unplaced(shapes, "LMP-0001", table) == [
        (
            "drawing.layout_unplaced",
            "dimension seat_diameter: no placement on its views passes the overlap lint",
        ),
        (
            "drawing.layout_unplaced",
            "tolerance seat_perpendicularity: its frame is drawn with dimension seat_diameter, which has no place",
        ),
    ]


def test_a_refusal_of_a_plane_datum_no_place_takes_names_the_frame_that_refers_to_it(
    shapes: dict[str, Any],
) -> None:
    """At 1:10 the diameter and its frame are placed, but datum A's indicator, which only the section holds, has no
    place: a frame is drawn with its datums' indicators, so the refusal names the seat's frame beside datum A."""
    table = SEAT_PLATE | {"sheet": {"sizes": ["A2"], "scale": "1:10"}}
    assert _unplaced(shapes, "LMP-0001", table) == [
        ("drawing.layout_unplaced", "datum A: no placement on its views passes the overlap lint"),
        (
            "drawing.layout_unplaced",
            "tolerance seat_perpendicularity: its frame is drawn with datum A, which has no place",
        ),
    ]


def _without_side(table: dict[str, Any], diameter: str, frames: list[dict[str, Any]]) -> dict[str, Any]:
    """``table`` with no side view, so no view draws the seat's own rim, and the seat's diameter ``diameter`` with
    each of ``frames`` hanging beneath it."""
    return table | {
        "views": [v for v in table["views"] if v["id"] != "side"],
        "features": table["features"] | {"seat": {"size": "general"}},
        "dimensions": [*table["dimensions"], {"id": diameter, "operation": "diameter", "features": ["seat"]}],
        "geometric_tolerances": frames,
    }


def _distinct_frames(count: int) -> list[dict[str, Any]]:
    return [_tolerance("LMP-0004", "seat_perpendicularity") | {"id": f"seat_p{n}"} for n in range(count)]


def _request(tmp_path: Path, table: dict[str, Any]) -> dict[str, Any]:
    """A ``draw_sheet`` request for LMP-0004 with ``table``, over copies of its STEP and features in ``tmp_path``."""
    (tmp_path / "project").mkdir()
    (tmp_path / "tmp").mkdir()
    step, features = (
        Path(shutil.copy(FIXTURE / name, tmp_path / "project" / name))
        for name in ("LMP-0004.step", "features.json")
    )
    return {
        "operation": "draw_sheet",
        "pn": "LMP-0004",
        "step": _ref(step),
        "features": _ref(features),
        "drawing": table,
        "defaults": DEFAULTS.model_dump(mode="json", by_alias=True, exclude_none=True),
        "title_block": TITLE_BLOCK,
    }


def test_a_refusal_with_more_frames_than_a_reply_holds_keeps_its_cause_and_counts_the_omitted(
    tmp_path: Path,
) -> None:
    """The no-side-view case, with 400 frames of the seat's perpendicularity under a 64-character diameter id: each
    frame is a finding of its own, and the findings together pass the 65,536 bytes the least ``maxMessageBytes``
    allows, though the request holds them once and fits. The reply still has the primary finding with the
    dimension's id and the reason, as many frames as the budget holds, and a last finding that counts the rest
    (PR #1667 review r1, P0)."""
    diameter = "d" * 64
    # no fit reaches the provider here, so the insert hole is no interface size
    head = D_HEAD | {"features": D_HEAD["features"] | {"insert_hole": {"size": "general"}}}
    table = _without_side(head, diameter, _distinct_frames(400))
    least = 65536
    request = _request(tmp_path, table)
    sent = framing.dumps(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "kernel/inspect",
            "params": messages.hook_params("kernel/inspect", str(tmp_path), str(tmp_path / "out"), request),
        }
    )
    assert len(sent) < least
    with provider(tmp_path, tmp_path / "tmp", limit=least) as host:
        assert host.initialized.result["limits"]["maxMessageBytes"] == least
        answer = host.inspect(tmp_path / "out", request)
    assert len(answer.body) <= least
    found = refusal(answer.result)
    assert found[0] == (
        "drawing.layout_unplaced",
        f"dimension {diameter}: no view draws seat's own rim, so no leader can end on it",
    )
    frames, (code, last) = found[1:-1], found[-1]
    assert 0 < len(frames) < 400
    assert all(
        m.startswith("tolerance seat_p")
        and m.endswith(f"drawn with dimension {diameter}, which has no place")
        for _, m in frames
    )
    assert (code, last) == (
        "drawing.layout_unplaced",
        f"{400 - len(frames)} further findings are omitted: a reply holds {least - 4096} bytes and 1000 findings",
    )
    assert answer.result["coverage"]["reason"].startswith(
        f"the sheet is refused: drawing.layout_unplaced: dimension {diameter}:"
    )


def test_a_refusal_of_an_axis_datum_cited_by_more_frames_than_a_reply_holds_counts_every_omitted_frame(
    tmp_path: Path,
) -> None:
    """Datum D on the knuckle's round, whose axis the sheet can't prove, is cited by 1,000 frames, the most a sheet
    holds: the refusal has 1,001 findings, the datum's and one for each frame, and the request and the findings
    all fit the reply's bytes. The reply holds 1,000 findings, the last of which counts the two it omits, so no
    frame goes unmarked (PR #1678 review r1, P2)."""
    head = D_HEAD | {
        "datum_features": D_HEAD["datum_features"] | {"D": {"feature": "knuckle_round", "role": "axis"}},
        "features": D_HEAD["features"]
        | {
            "insert_hole": {"size": "general"},
            "knuckle_round": {"size": "general"},
            "seat": {"size": "general"},
        },
        "dimensions": [
            *D_HEAD["dimensions"],
            {"id": "knuckle_round_diameter", "operation": "diameter", "features": ["knuckle_round"]},
        ],
        "geometric_tolerances": [
            _tolerance("LMP-0004", "insert_hole_coaxiality")
            | {"id": f"coax_{n}", "features": ["seat"], "datum_frame": ["D"]}
            for n in range(1000)
        ],
    }
    request = _request(tmp_path, head)
    with provider(tmp_path, tmp_path / "tmp") as host:
        answer = host.inspect(tmp_path / "out", request)
    found = refusal(answer.result)
    assert len(found) == 1000
    assert found[0][1].startswith("datum D: role axis: knuckle_round isn't a whole bore or shaft")
    assert found[1:-1] == [
        ("drawing.unsupported", f"tolerance coax_{n}: datum D isn't drawn, so neither is its frame")
        for n in range(998)
    ]
    assert found[-1] == (
        "drawing.unsupported",
        "2 further findings are omitted: a reply holds 12582912 bytes and 1000 findings",
    )


def test_an_auto_refusal_keeps_the_scale_as_its_primary_finding_and_each_frame_whole(
    shapes: dict[str, Any],
) -> None:
    """The no-side-view case at ``auto`` with 100 frames of distinct ids: no scale places the seat's diameter, so the
    sheet is too small at the first. That finding names the scale and the dimension, and the 100 frames follow it,
    one finding each and none cut (PR #1667 review r1, P2)."""
    table = _without_side(D_HEAD, "seat_diameter", _distinct_frames(100)) | {
        "sheet": {"sizes": ["A2"], "scale": "auto"}
    }
    found = _unplaced(shapes, "LMP-0004", table)
    assert found[0][0] == "drawing.sheet_too_small"
    assert found[0][1].endswith(
        "; at 2:1, dimension seat_diameter: no view draws seat's own rim, so no leader can end on it"
    )
    assert found[1:] == [
        (
            "drawing.layout_unplaced",
            f"tolerance seat_p{n}: its frame is drawn with dimension seat_diameter, which has no place",
        )
        for n in range(100)
    ]


LAMP_VIEWS = {
    "LMP-0001": {
        "boss_diameter": "plan",
        "seat_diameter": "plan",
        "seat_perpendicularity": "plan",
        "cavity_inner_wall_diameter": "underside",
        "cavity_outer_wall_diameter": "underside",
        "clip_pocket_diameter": "underside",
        "rim_diameter": "underside",
        "cavity_wall_height": "section_profile",
        "cavity_roof_thickness": "section_profile",
        "plate_thickness": "section_profile",
        "datum_A": "section_profile",
        "datum_B": "plan",
        "note_flag_3": "plan",
    },
    "LMP-0004": {
        "counterbore_depth": "plan",
        "knuckle_width": "plan",
        "seat_diameter": "side",
        "seat_counterbore_diameter": "side",
        "seat_perpendicularity": "side",
        "insert_hole_diameter": "underside",
        "insert_hole_coaxiality": "underside",
        "socket_boss_diameter": "underside",
        "cap_diameter": "section_mid",
        "insert_floor_thickness": "section_mid",
        "cable_entry_depth": "section_mid",
        "cap_inner_depth": "section_mid",
        "datum_A": "plan",
        "datum_B": "side",
        "datum_C": "section_mid",
        "form_profile_on_neck_transition": "plan",
        "form_profile_on_shade_profile": "plan",
        "form_profile_on_shade_profile_2": "end",
        "form_profile_on_shade_profile_3": "underside",
    },
}
"""The golden of (characteristic, view) on the verbatim blocks with their fits: each placed dimension and frame, each
profile frame, datum indicator and note flag (``lamp_views``, read from the painted list) in the view the score picks
for it (design-v8.8 §M6.4d, bead bhn-bn3w.9.14), its feature at true size or edge-on, no hidden
edge under it, its datum in the same view, ties to the earlier view. A section holds only what no orthographic view
holds (``section_layout.split``)."""


@dataclasses.dataclass(frozen=True)
class _Fitted:
    """A lamp sheet with its fits, and each score ``layout.view_score`` gave while it was composed: the view, the
    features, the datum features and the marks."""

    sheet: Sheet
    scores: list[tuple[str, tuple[str, ...], tuple[str | None, ...], tuple[bool, bool, bool]]]


class _Scored:
    """``layout.view_score`` that keeps each score it gives."""

    def __init__(self, score: Any) -> None:
        self.score, self.scores = score, []

    def __call__(self, view: Any, names: Any, datums: Any, features: Any) -> Any:
        marks = self.score(view, names, datums, features)
        self.scores.append((view.plan.id, tuple(names), tuple(datums), marks))
        return marks


@pytest.fixture(scope="module")
def fitted_lamps(shapes: dict[str, Any]) -> dict[str, _Fitted]:
    """Both lamp sheets with their fits, at auto scale: the verbatim reference blocks, which several tests read. Each
    takes a minute or more to compose, so a module composes them once (``--dist loadscope`` keeps the module on one
    worker)."""
    out = {}
    for pn in LAMP_VIEWS:
        scored = _Scored(layout_module.view_score)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(layout_module, "view_score", scored)
            out[pn] = _Fitted(_fitted(shapes, pn, REFERENCE_BLOCKS[pn]), scored.scores)
    return out


def _datum_view(sheet: Sheet, datum: Any) -> str | None:
    """The view a datum's painted triangle stands in: on a plane's edge in a view that sees it edge-on, or on the
    diameter it hangs from or stands in line with, in that diameter's view."""
    owner = f"datum_{datum.label}"
    triangles = checks._triangles(sheet, owner)
    if len(triangles) != 1:
        return None
    feature = sheet.features[datum.feature]
    if isinstance(feature, PlaneFeature):
        found = [
            view.plan.id
            for view in sheet.drawn_views
            if edge_on(view, feature) and checks._base_on_edge(view, feature, triangles[0])
        ]
    else:
        sizes = [d for d in sheet.model.dimensions if d.operation == "diameter" and d.detail is None]
        placed = {d.id: d.view for d in sheet.dimensions}
        found = [
            placed[size.id]
            for size in sizes
            if checks._hangs_from(sheet, triangles[0], size.id) or checks._in_line(sheet, triangles[0], size)
        ]
    return found[0] if len(found) == 1 else None


def _anchored_view(sheet: Sheet, owner: str, ends: list[Point], seen: Any, reach: float) -> str | None:
    """The one view of ``seen``'s views with a point it sees within ``reach`` of one of ``ends``."""
    found = {
        view
        for view in seen.views
        if view in sheet.views
        for point in seen.anchors(view)
        for end in ends
        if (sheet.views[view].to_sheet(point) - end).length() <= reach
    }
    return found.pop() if len(found) == 1 else None


def _placed(sheet: Sheet) -> dict[str, str]:
    return {d.id: d.view for d in sheet.dimensions} | {f.id: f.view for f in sheet.frames}


def lamp_views(sheet: Sheet) -> dict[str, str | None]:
    """Each scored characteristic's view, read from the painted list: each placed dimension and frame; each profile
    frame by the point its leader ends on; each datum indicator by what its triangle stands on; each note flag by
    the point of its feature nearest its frame's centre."""
    out: dict[str, str | None] = {d.id: d.view for d in sheet.dimensions}
    out |= {f.id: f.view for f in sheet.frames}
    for profile in sheet.model.profiles:
        ends = [end for leader in leaders(sheet.annotations, profile.owner) for end in (leader.a, leader.b)]
        out[profile.owner] = _anchored_view(sheet, profile.owner, ends, profile, ON_GEOMETRY_MM)
    for datum in requested_datums(sheet.record):
        out[f"datum_{datum.label}"] = _datum_view(sheet, datum)
    for flag in sheet.model.flags:
        boxes = [p.box for p in sheet.annotations if p.owner == flag.owner and isinstance(p, Rect)]
        centres = [Point((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2) for b in boxes]
        out[flag.owner] = _anchored_view(sheet, flag.owner, centres, flag, FLAG_REACH_MM + 1e-6)
    return out


def test_each_lamp_characteristic_lands_in_the_view_its_score_picks(fitted_lamps: dict[str, _Fitted]) -> None:
    for pn, expected in LAMP_VIEWS.items():
        sheet = fitted_lamps[pn].sheet
        assert check_sheet(sheet) == [], pn
        assert lamp_views(sheet) == expected, pn


PAINTED_ONLY = {
    "LMP-0001": ("datum_A", "datum_B", "note_flag_3"),
    "LMP-0004": (
        "datum_A",
        "datum_B",
        "datum_C",
        "form_profile_on_neck_transition",
        "form_profile_on_shade_profile",
    ),
}
"""The golden's characteristics that ``sheet.dimensions`` and ``sheet.frames`` don't hold: the painted list alone says
where they stand."""


@pytest.mark.parametrize(
    ("pn", "owner"), [(pn, owner) for pn, owners in PAINTED_ONLY.items() for owner in owners]
)
def test_a_painted_only_characteristic_moved_to_another_view_fails_the_lamp_golden(
    fitted_lamps: dict[str, _Fitted], pn: str, owner: str
) -> None:
    """Each item the golden reads from the painted list alone, its strokes moved by the offset between its view and
    another view's origin, no longer reads as in its view, while the placed dimensions and frames, all that round 1's
    golden compared, read the same."""
    sheet = fitted_lamps[pn].sheet
    here = LAMP_VIEWS[pn][owner]
    assert here is not None
    views = {v.plan.id: v for v in sheet.drawn_views}
    for other in (v for v in views if v != here):
        by = views[other].origin - views[here].origin
        moved = copy.copy(sheet)
        moved.annotations = [_shifted(p, by) if p.owner == owner else p for p in sheet.annotations]
        assert lamp_views(moved)[owner] != here, (owner, other)
        assert _placed(moved) == _placed(sheet)


def test_the_base_plate_s_seat_frame_scores_no_datum_in_the_plan_where_datum_a_cant_stand(
    fitted_lamps: dict[str, _Fitted],
) -> None:
    """``seat_perpendicularity`` refers to A, the bed, which the plan sees face-on and only the section draws: its
    indicator leaves the orthographic views' annotations. The seat's diameter, which carries the frame, still scores
    against A, so no orthographic view gets the datum mark for it."""
    seat = [
        marks
        for view, names, datums, marks in fitted_lamps["LMP-0001"].scores
        if names == ("seat",) and datums
    ]
    assert seat
    assert all(not marks[2] for marks in seat)
    plan = [
        marks
        for view, names, datums, marks in fitted_lamps["LMP-0001"].scores
        if names == ("seat",) and view == "plan"
    ]
    assert plan and all(not marks[2] for marks in plan)
