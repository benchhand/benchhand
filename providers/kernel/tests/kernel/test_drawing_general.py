# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diameter the sheet adds for a ``size = "general"`` feature that no dimension of the table sizes (design-v8.7
§10 Part sheets; bead bhn-hdcaj.36, M4.15b; ``drawing/general.py``), on small build123d parts composed in process
and checked as ``draw_sheet`` checks them. The lamp's own cases are in ``test_drawing_frame.py``."""

from __future__ import annotations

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
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing  # noqa: E402
from benchhand_kernel.drawing.checks import check_sheet  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.fits import Fit  # noqa: E402
from benchhand_kernel.drawing.general import MODEL_NOTE, is_model_note  # noqa: E402
from benchhand_kernel.drawing.primitives import Text  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_whole_axes  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402
from OCP.BRep import BRep_Tool  # noqa: E402
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: E402
from test_drawing_frame import DEFAULTS  # noqa: E402

TITLE = Title("PRT-0001", "Plate", "PETG", "As printed", "v0.1.0", "2026-12-28")


def _patch(support: str, point: tuple[float, ...], normal: tuple[float, ...]) -> dict[str, Any]:
    return {
        "locator": {"patches": [{"support_type": support, "point_mm": list(point), "normal": list(normal)}]}
    }


PLATE = bd.Box(40, 30, 10) - bd.Cylinder(4, 10)
"""A 40 x 30 x 10 mm plate with a ⌀8 through-bore along z."""
PLATE_FEATURES = {
    "top": _patch("plane", (10.0, 10.0, 5.0), (0.0, 0.0, 1.0)),
    "bottom": _patch("plane", (10.0, 10.0, -5.0), (0.0, 0.0, -1.0)),
    "right": _patch("plane", (20.0, 5.0, 0.0), (1.0, 0.0, 0.0)),
    "bore": _patch("cylinder", (4.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
}
TAB = bd.Box(30, 20, 10) + bd.Pos(15, 0, 0) * bd.Cylinder(10, 10)
"""A 30 x 20 x 10 mm tab with a rounded end: half a ⌀20 cylinder at x = 15."""
TAB_FEATURES = {
    "top": _patch("plane", (0.0, 0.0, 5.0), (0.0, 0.0, 1.0)),
    "right": _patch("plane", (0.0, 10.0, 0.0), (0.0, 1.0, 0.0)),
    "end": _patch("cylinder", (25.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
}


def _table(axis: str = "bore", **changes: Any) -> dict[str, Any]:
    """A plan down the frame's z, its origin where ``axis`` meets the top."""
    table: dict[str, Any] = {
        "type": "detail",
        "coordinate_frame": {
            "origin": {"intersection": ["top", axis]},
            "z": {"normal_to": "top"},
            "x": {"normal_to": "right"},
        },
        "views": [{"id": "plan", "kind": "orthographic", "normal_to": "top"}],
        "features": {"bore": {"size": "general"}},
        "edges": {"external": [-0.2, 0.0], "internal": [0.0, 0.2]},
        "surface_texture": {"open": "no as-printed PETG roughness is specified"},
        "sheet": {"sizes": ["A3"], "scale": "1:1"},
    }
    return table | changes


def _compose(shape: Any, features: dict[str, Any], table: dict[str, Any]) -> Sheet:
    return compose(shape, features, Asked(ProjectPartDrawing.model_validate(table), DEFAULTS), TITLE)


def _refusal(shape: Any, features: dict[str, Any], table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as refusal:
        _compose(shape, features, table)
    return [(f.code, f.message) for f in refusal.value.findings]


def _values(sheet: Sheet, owner: str) -> list[str]:
    return [
        p.text for p in sheet.annotations if isinstance(p, Text) and p.role == "value" and p.owner == owner
    ]


@pytest.fixture(scope="module")
def plate() -> Sheet:
    return _compose(PLATE, PLATE_FEATURES, _table())


def test_a_general_size_on_a_whole_bore_no_dimension_sizes_is_drawn_as_its_diameter(plate: Sheet) -> None:
    """The bore is ``size = "general"`` and the table has no dimension: the sheet adds and paints its diameter."""
    assert check_sheet(plate) == []
    assert [(d.id, d.operation, d.features) for d in plate.record.dimensions or ()] == [
        ("bore_diameter", "diameter", ["bore"])
    ]
    assert [(d.id, d.value) for d in plate.model.dimensions] == [("bore_diameter", 8.0)]
    assert _values(plate, "bore_diameter") == ["\u23008"]


def test_the_added_diameter_is_reconciled_as_the_tables_own_are(plate: Sheet) -> None:
    """Its painted items gone, the sheet is refused as for a table's dimension left out, so the added size is never
    credited unpainted."""
    unpainted = replace(plate, annotations=[p for p in plate.annotations if p.owner != "bore_diameter"])
    assert [(f.code, f.message) for f in check_sheet(unpainted)] == [
        (
            "drawing.characteristic_missing",
            "dimension bore_diameter: the sheet paints no value, not its value \u23008",
        )
    ]


def test_a_feature_a_table_dimension_already_sizes_gets_no_second_diameter() -> None:
    table = _table(dimensions=[{"id": "bore_d", "operation": "diameter", "features": ["bore"]}])
    sheet = _compose(PLATE, PLATE_FEATURES, table)
    assert check_sheet(sheet) == []
    assert [d.id for d in sheet.model.dimensions] == ["bore_d"]


GENERAL_REFUSED = (
    "size general: no [drawing] dimension gives its size, and it is no whole bore or shaft whose diameter the sheet "
    "adds, so the sheet can't paint it"
)


def _notes(sheet: Sheet, owner: str = "model") -> list[str]:
    """The notes of ``owner`` as painted, without their numbers."""
    return [
        p.text.partition(". ")[2]
        for p in sheet.annotations
        if isinstance(p, Text) and p.role == "note" and p.owner == owner
    ]


def test_a_general_size_on_a_cylinder_of_less_than_a_turn_is_covered_by_the_model_note() -> None:
    """The tab's rounded end is half a cylinder, so the sheet adds no diameter for it: the model defines it under the
    title block's general tolerance, and the sheet draws one note and no dimension (batch H(a), lead's D1(a))."""
    sheet = _compose(TAB, TAB_FEATURES, _table("end", features={"end": {"size": "general"}}))
    assert check_sheet(sheet) == []
    assert sheet.model.model_defined == ("end",)
    assert _notes(sheet) == [MODEL_NOTE]
    assert sheet.model.dimensions == () and sheet.record.dimensions in (None, [])


def test_a_general_size_on_a_plane_is_covered_by_the_model_note() -> None:
    sheet = _compose(PLATE, PLATE_FEATURES, _table(features={"top": {"size": "general"}}))
    assert check_sheet(sheet) == []
    assert sheet.model.model_defined == ("top",)
    assert _notes(sheet) == [MODEL_NOTE]
    assert sheet.model.dimensions == ()


def test_the_model_note_is_drawn_once_for_any_number_of_features_and_in_the_notes_area(plate: Sheet) -> None:
    """Three features it covers, a whole bore that keeps its diameter, and a table note: one model note, after the
    table's, and the bore is no part of it."""
    features = {name: {"size": "general"} for name in ("top", "bottom", "right", "bore")}
    table = _table(features=features, notes=[{"kind": "process", "text": "Remove burrs."}])
    sheet = _compose(PLATE, PLATE_FEATURES, table)
    assert check_sheet(sheet) == []
    assert sheet.model.model_defined == ("bottom", "right", "top")
    assert [d.id for d in sheet.model.dimensions] == ["bore_diameter"]
    assert _notes(sheet) == [MODEL_NOTE]
    assert _notes(sheet, "notes") == ["Dimensions in mm.", "Remove burrs."]
    assert sheet.model.notes == ("Remove burrs.",), (
        "the record's notes only: the model note isn't one of them"
    )
    assert _notes(plate) == [], "a sheet with no feature the model defines draws no model note"


def test_the_model_note_is_checked_as_painted_exactly_once_and_only_when_a_feature_needs_it() -> None:
    sheet = _compose(PLATE, PLATE_FEATURES, _table(features={"top": {"size": "general"}}))
    missing = replace(sheet, annotations=[p for p in sheet.annotations if p.owner != "model"])
    assert [f.code for f in check_sheet(missing)] == ["drawing.characteristic_missing"]
    assert "model note" in check_sheet(missing)[0].message
    twice = replace(
        sheet, annotations=[*sheet.annotations, *(p for p in sheet.annotations if p.owner == "model")]
    )
    assert [f.code for f in check_sheet(twice)] == ["drawing.characteristic_missing"]
    unneeded = replace(sheet, model=replace(sheet.model, model_defined=()))
    assert [f.code for f in check_sheet(unneeded)] == ["drawing.characteristic_missing"]


def test_a_general_size_is_no_dimension_the_reconciliation_could_credit() -> None:
    """The feature is covered by the note, not painted: the painted list holds the table's dimensions only."""
    table = _table(
        features={"top": {"size": "general"}, "bore": {"size": "general"}},
        dimensions=[{"id": "bore_d", "operation": "diameter", "features": ["bore"]}],
    )
    sheet = _compose(PLATE, PLATE_FEATURES, table)
    assert [d.id for d in sheet.model.dimensions] == ["bore_d"]
    assert [d.id for d in sheet.record.dimensions or ()] == ["bore_d"]
    assert sheet.model.model_defined == ("top",)


def test_a_general_size_on_a_feature_the_record_doesn_t_name_is_unknown_not_covered() -> None:
    table = _table(features={"bore": {"size": "general"}, "ghost": {"size": "general"}})
    assert _refusal(PLATE, PLATE_FEATURES, table) == [
        ("drawing.feature_unknown", "feature ghost: features.json names no such feature of the part")
    ]


@pytest.mark.parametrize("normal", [(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0)], ids=["outward", "reversed"])
def test_a_general_size_whose_witness_normal_isn_t_its_face_s_is_unknown_not_covered(
    normal: tuple[float, ...],
) -> None:
    """The frame stands on its own id of the bore, so only the general size reads ``bore``'s patch. With the bore's
    outward normal it is the whole bore and gets its diameter; reversed, a unit vector that points into the plate,
    it matches no face, which is no proof that the bore needs no diameter: the sheet is refused, not drawn with the
    model note (PR #1534 r1, P0)."""
    features = PLATE_FEATURES | {
        "axis": PLATE_FEATURES["bore"],
        "bore": _patch("cylinder", (4.0, 0.0, 0.0), normal),
    }
    table = _table("axis")
    if normal[0] < 0:
        sheet = _compose(PLATE, features, table)
        assert check_sheet(sheet) == []
        assert [d.id for d in sheet.model.dimensions] == ["bore_diameter"]
        assert sheet.model.model_defined == ()
        return
    assert _refusal(PLATE, features, table) == [
        (
            "drawing.feature_unknown",
            "feature bore: patch 0 matches no cylinder face of the part's STEP at its witness point with its normal",
        )
    ]


def test_a_covered_feature_s_witness_on_no_face_of_its_kind_is_unknown_not_covered() -> None:
    """The bottom's witness named as a cone, a support the layer resolves no feature on: no cone face holds it, so
    the note doesn't cover the bottom."""
    features = PLATE_FEATURES | {"bottom": _patch("cone", (10.0, 10.0, -5.0), (0.0, 0.0, -1.0))}
    table = _table(features={"bore": {"size": "general"}, "bottom": {"size": "general"}})
    assert _refusal(PLATE, features, table) == [
        (
            "drawing.feature_unknown",
            "feature bottom: patch 0 matches no cone face of the part's STEP at its witness point with its normal",
        )
    ]
    assert _compose(PLATE, PLATE_FEATURES, table).model.model_defined == ("bottom",)


def _all_notes(sheet: Sheet) -> list[str]:
    """Every note the sheet paints, whoever owns it, without its number."""
    return [p.text.partition(". ")[2] for p in sheet.annotations if isinstance(p, Text) and p.role == "note"]


@pytest.mark.parametrize(
    "text", [MODEL_NOTE, MODEL_NOTE.lower(), MODEL_NOTE + " ", f" {MODEL_NOTE}".replace(": ", ":  ")]
)
def test_a_record_note_with_the_model_note_s_text_stands_for_it_and_is_shown_once(text: str) -> None:
    """The record may state the note itself, in any case and spacing: the sheet keeps the record's note as authored,
    in the notes area, adds no copy, and the reconciliation counts the text across every note, so a second copy is
    refused (PR #1534 r1, P0)."""
    table = _table(features={"top": {"size": "general"}}, notes=[{"kind": "process", "text": text}])
    sheet = _compose(PLATE, PLATE_FEATURES, table)
    assert check_sheet(sheet) == []
    assert sheet.model.model_defined == ("top",)
    authored = _notes(sheet, "notes")[1:]
    assert len(authored) == 1 and is_model_note(authored[0])
    assert [n for n in _all_notes(sheet) if is_model_note(n)] == authored
    assert _notes(sheet, "notes") == ["Dimensions in mm.", *authored]
    assert _notes(sheet) == [], "no generated copy beside the record's"
    assert sheet.model.notes == (text,)
    first, kept = (p for p in sheet.annotations if isinstance(p, Text) and p.owner == "notes")
    assert kept.box.x0 == first.box.x0 and kept.box.y0 > first.box.y0, "the next line of the notes"
    copy = replace(kept, owner="model", box=replace(kept.box, y0=kept.box.y0 + 5, y1=kept.box.y1 + 5))
    twice = replace(sheet, annotations=[*sheet.annotations, copy])
    assert ("drawing.characteristic_missing", True) in [
        (f.code, "model note" in f.message) for f in check_sheet(twice)
    ]


def test_two_record_notes_with_the_model_note_s_text_are_refused_not_dropped() -> None:
    notes = [{"kind": "process", "text": MODEL_NOTE}, {"kind": "process", "text": MODEL_NOTE.upper()}]
    table = _table(features={"top": {"size": "general"}}, notes=notes)
    assert [
        (code, "2 notes state the model note" in message)
        for code, message in _refusal(PLATE, PLATE_FEATURES, table)
    ] == [("drawing.unsupported", True)]


def test_two_record_notes_with_the_model_note_s_text_stand_when_the_model_defines_no_feature() -> None:
    """Without a general size the model defines, the note is no one's: the record's notes are only notes."""
    notes = [{"kind": "process", "text": MODEL_NOTE}, {"kind": "process", "text": MODEL_NOTE.upper()}]
    sheet = _compose(PLATE, PLATE_FEATURES, _table(notes=notes))
    assert sheet.model.model_defined == ()
    assert check_sheet(sheet) == []


def test_the_note_covers_a_size_only_not_the_other_fields_of_a_feature() -> None:
    table = _table(features={"top": {"size": "general", "tolerance_policy": "fine"}})
    assert [code for code, _ in _refusal(PLATE, PLATE_FEATURES, table)] == ["drawing.unsupported"]


def test_a_definition_other_than_model_and_drawing_leaves_the_size_refused() -> None:
    """The note says the model defines what the drawing doesn't: it applies only under ``model_and_drawing``."""
    other = DEFAULTS.model_copy(update={"definition": "drawing_only"})
    asked = Asked(ProjectPartDrawing.model_validate(_table(features={"top": {"size": "general"}})), other)
    with pytest.raises(DrawingRefused) as refusal:
        compose(PLATE, PLATE_FEATURES, asked, TITLE)
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        ("drawing.unsupported", f"feature top: {GENERAL_REFUSED}")
    ]


def test_a_general_size_a_fit_names_on_no_whole_axis_is_refused_not_covered() -> None:
    """A fit has to be painted on a dimension, which the model note isn't."""
    table = _table(features={"top": {"size": "general"}})
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(PLATE, PLATE_FEATURES, table, Fit("top", "IF-001", None, 8.0, -0.04, 0.04))
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        ("drawing.unsupported", f"feature top: {GENERAL_REFUSED}")
    ]


def test_a_general_size_whose_added_id_the_table_already_uses_is_refused() -> None:
    """The table's ``bore_diameter`` is the plate's thickness: the sheet adds no second dimension of that id."""
    taken = [{"id": "bore_diameter", "operation": "thickness", "features": ["top", "bottom"]}]
    assert _refusal(PLATE, PLATE_FEATURES, _table(dimensions=taken)) == [
        ("drawing.unsupported", f"feature bore: {GENERAL_REFUSED}")
    ]


def _fitted(shape: Any, features: dict[str, Any], table: dict[str, Any], *fits: Fit) -> Sheet:
    """The sheet of ``table`` with ``fits``, for a host that negotiated ``fit-diameter``."""
    asked = Asked(ProjectPartDrawing.model_validate(table), DEFAULTS, fits, fit_diameters=True)
    return compose(shape, features, asked, TITLE)


_FITTED = {
    "general-limits": ("general", Fit("bore", "IF-001", None, 8.0, -0.04, 0.04), "\u23008 \u00b10.04"),
    "interface-limits": ("interface", Fit("bore", "IF-001", None, 8.0, -0.04, 0.04), "\u23008 \u00b10.04"),
    "interface-unconfirmed": (
        "interface",
        Fit("bore", "IF-001", None, 8.0, -0.04, 0.04, unconfirmed=True),
        "\u23008 \u00b10.04 unconfirmed",
    ),
    "interface-class": ("interface", Fit("bore", "IF-001", "H7", 8.0), "\u23008 H7"),
}


@pytest.mark.parametrize(("size", "fit", "painted"), _FITTED.values(), ids=_FITTED.keys())
def test_a_fitted_size_no_dimension_gives_on_a_whole_bore_is_drawn_as_its_diameter_with_its_fit(
    size: str, fit: Fit, painted: str
) -> None:
    """A fit names the bore, whose size no dimension gives: the sheet adds ``bore_diameter``, follows it with the fit
    as a table dimension would be, and passes every check (bead bhn-hdcaj.36, D2, reversing part two's "no added
    diameter")."""
    sheet = _fitted(PLATE, PLATE_FEATURES, _table(features={"bore": {"size": size}}), fit)
    assert check_sheet(sheet) == []
    assert [(d.id, d.operation, d.features) for d in sheet.record.dimensions or ()] == [
        ("bore_diameter", "diameter", ["bore"])
    ]
    assert _values(sheet, "bore_diameter") == [painted]


def test_a_fit_whose_size_isn_t_the_added_diameter_s_is_refused() -> None:
    """The fit states limits of a 7 mm size and the bore measures 8: they would shift the stated interval to another
    size, so the sheet is refused, as on a table dimension."""
    table = _table(features={"bore": {"size": "interface"}})
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(PLATE, PLATE_FEATURES, table, Fit("bore", "IF-001", None, 7.0, -0.04, 0.04))
    assert [f.code for f in refusal.value.findings] == ["drawing.fit_mismatch"]
    assert "the fit IF-001 states the size 7 mm" in refusal.value.findings[0].message


NOTCHED = (
    bd.Box(40, 30, 10)
    - bd.Cylinder(4, 10)
    - bd.Pos(0, 12, 4) * bd.Box(60, 20, 10)
    - bd.Pos(0, -12, -4) * bd.Box(60, 20, 10)
)
"""The plate with its north side cut away above z = -1 (y >= 2) and its south side below z = 1 (y <= -2): the bore's
wall keeps its seam at +x, but no section of it is a whole circle."""
NOTCHED_FEATURES = PLATE_FEATURES | {
    "top": _patch("plane", (10.0, -5.0, 5.0), (0.0, 0.0, 1.0)),
    "right": _patch("plane", (20.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
}


INTERFACE_REFUSED = GENERAL_REFUSED.replace("size general", "size interface")


@pytest.mark.parametrize(
    ("shape", "features", "name"),
    [(TAB, TAB_FEATURES, "end"), (NOTCHED, NOTCHED_FEATURES, "bore")],
    ids=["half-cylinder", "wall-a-cut-opens"],
)
def test_a_fitted_interface_size_on_no_whole_bore_or_shaft_is_refused(
    shape: Any, features: dict[str, Any], name: str
) -> None:
    """The tab's rounded end is half a cylinder, and the notched plate's bore is a wall a cut opens: neither is a
    whole bore by its trims, so no diameter carries the fit, and the sheet is refused by the feature's size."""
    table = _table(name, features={name: {"size": "interface"}})
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shape, features, table, Fit(name, "IF-001", None, 8.0, -0.04, 0.04))
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        ("drawing.unsupported", f"feature {name}: {INTERFACE_REFUSED}")
    ]


def test_a_general_size_on_a_bore_whose_wall_a_cut_opens_is_covered_by_the_model_note_not_given_a_diameter() -> (
    None
):
    """The bore's cylinder face still spans a full turn of its angle at the seam, but its trims leave less than a turn
    at each end, so it is no whole bore and the sheet adds no diameter for the top arc it still shows (PR #1490 review
    r1, P0): the model defines it."""
    sheet = _compose(NOTCHED, NOTCHED_FEATURES, _table())
    assert check_sheet(sheet) == []
    assert sheet.model.dimensions == ()
    assert sheet.model.model_defined == ("bore",)
    assert _notes(sheet) == [MODEL_NOTE]


STACK = (
    bd.Pos(0, 0, 10) * bd.Box(40, 30, 4)
    + bd.Box(40, 30, 4)
    + bd.Pos(0, 12, 5) * bd.Box(40, 6, 6)
    - bd.Pos(0, 0, 5) * bd.Cylinder(3, 30)
)
"""Two 4 mm plates, z 8 to 12 and -2 to 2, joined by a rib along their north edge, with air between them over the
⌀6 bore through both: the front bore's rim hides the rear bore's in a plan from the top."""
STACK_FEATURES = {
    "top": _patch("plane", (10.0, 0.0, 12.0), (0.0, 0.0, 1.0)),
    "right": _patch("plane", (20.0, 0.0, 10.0), (1.0, 0.0, 0.0)),
    "front_bore": _patch("cylinder", (3.0, 0.0, 10.0), (-1.0, 0.0, 0.0)),
    "rear_bore": _patch("cylinder", (3.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
}


def test_a_diameter_on_a_bore_whose_rim_a_nearer_bore_hides_is_unplaced() -> None:
    """Seen from the top, the rear bore's opening is clear through the front bore, but its rim is behind the front
    bore's on the same circle: the leader of the rear bore's diameter must not end on the front bore's rim, so the
    plan places it nowhere (PR #1490 review r1, P0)."""
    table = _table("rear_bore", features={"rear_bore": {"size": "general"}})
    refusals = _refusal(STACK, STACK_FEATURES, table)
    assert {code for code, _ in refusals} == {"drawing.layout_unplaced"}
    assert "rear_bore_diameter" in refusals[0][1]


HAIRLINE = (
    bd.Box(40, 30, 4)
    + bd.Pos(0, 12, 3) * bd.Box(40, 6, 2)
    + bd.Pos(0, 6, 3.5) * bd.Box(0.5, 6, 1)
    + bd.Pos(0, 0, 3.5) * (bd.Cylinder(3 + 4e-5, 1) - bd.Cylinder(3 - 4e-5, 1))
    - bd.Cylinder(3, 4)
)
"""A 4 mm plate, z -2 to 2, with a ⌀6 through-bore, and over the bore's rim, z 3 to 4, an annulus from r = 3 - 4e-5 to
3 + 4e-5 mm, held by a 0.5 mm bar to a block on the plate: one solid, and nothing between the annulus and the viewer."""
HAIRLINE_FEATURES = {
    "top": _patch("plane", (10.0, 0.0, 2.0), (0.0, 0.0, 1.0)),
    "right": _patch("plane", (20.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
    "rear_bore": _patch("cylinder", (3.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
}


def test_a_diameter_on_a_bore_whose_rim_a_hairline_annulus_hides_is_unplaced() -> None:
    """A nearer annulus a few micrometres either side of the bore's rim leaves the rays a tolerance beside the rim
    clear, but a ray from the rim itself meets it, so the leader may not end on the circle the plan draws there (PR #1490
    review r2, P0)."""
    assert len(HAIRLINE.solids()) == 1
    assert (
        HAIRLINE.intersect(bd.Edge.make_line((3, 0, 2), (3, 0, 6))) is not None
    )  # the annulus is over the rim
    table = _table("rear_bore", features={"rear_bore": {"size": "general"}})
    refusals = _refusal(HAIRLINE, HAIRLINE_FEATURES, table)
    assert {code for code, _ in refusals} == {"drawing.layout_unplaced"}
    assert "rear_bore_diameter" in refusals[0][1]


def _half_wall_copies() -> bd.Compound:
    """Two distinct faces of one half cylinder, ⌀6, z 0 to 10, opposite in orientation, on the same boundary edges."""
    half = bd.Cylinder(3, 10) & bd.Pos(0, 5, 0) * bd.Box(20, 10, 20)
    wall = next(f for f in half.faces() if f.geom_type == bd.GeomType.CYLINDER)
    twin = bd.Face(
        BRepBuilderAPI_MakeFace(BRep_Tool.Surface_s(wall.wrapped), wall.outer_wire().wrapped).Face()
    )
    return bd.Compound([wall, bd.Face(twin.wrapped.Reversed())])


def test_two_opposite_copies_of_half_a_wall_are_no_whole_bore() -> None:
    """The copies reuse their boundary edges, so their arcs add up to a full turn at each end: but the STEP is no
    closed solid, so the id resolves to nothing (PR #1490 review r2, P0)."""
    shape = _half_wall_copies()
    assert len(shape.faces()) == 2 and not shape.solids()
    up = {"support_type": "cylinder", "point_mm": [0.0, 3.0, 5.0]}
    features = {
        "bore": {
            "locator": {"patches": [up | {"normal": [0.0, 1.0, 0.0]}, up | {"normal": [0.0, -1.0, 0.0]}]}
        }
    }
    assert resolve_whole_axes(shape, features, {"bore"}) == {}


def test_a_step_that_is_no_one_closed_solid_leaves_its_features_unsupported() -> None:
    """Every feature a sheet reads on a STEP of faces and no solid is ``drawing.unsupported``, even one the faces hold,
    and the model note doesn't cover a general size on one: the model isn't a sound one."""
    faces = bd.Compound(PLATE.faces())
    assert [code for code, _ in _refusal(faces, PLATE_FEATURES, _table())] == ["drawing.unsupported"]
    table = _table(features={"top": {"size": "general"}})
    assert [code for code, _ in _refusal(faces, PLATE_FEATURES, table)] == ["drawing.unsupported"]
