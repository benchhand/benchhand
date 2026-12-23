# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Detail views on part sheets (design-v8.7 §10 Part sheets, Detail views; §14 M4.14; bead bhn-hdcaj.14).

``bracket-sheet-detail`` (``tests/fixtures/bracket-sheet-detail``) is ``bracket-sheet`` with two detail views on
BRK-0001's sheet: A, the outer bend R4 at 4:1, and B, the 6 mm hole at 5:1, whose own diameter is drawn in the
detail. The sheet's painted list, the refusal of an unknown feature and the findings of the sheet's own checks come
through ``draw_sheet`` on the real provider; the geometry of the views and the negative cases of the two detail
checks (``detail.boundary``, ``detail.label``), which change the painted primitives, run in process on the same STEP.
The module builds the part and draws the sheet once. The provider takes a few seconds, so these run in the kernel
suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from test_drawing import SUITE, Built, _build, draw, refusal

if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import json  # noqa: E402

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks, detail, detail_checks  # noqa: E402
from benchhand_kernel.drawing.compose import compose  # noqa: E402
from benchhand_kernel.drawing.detail import DetailView  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment  # noqa: E402
from benchhand_kernel.drawing.primitives import Circle, Line, Text  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

PROJECT = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "bracket-sheet-detail"
TABLE = tomllib.loads((PROJECT / "parts" / "BRK-0001" / "part.toml").read_text(encoding="utf-8"))["drawing"]
DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]
SOURCE = (PROJECT / "parts" / "BRK-0001" / "model.py").read_text(encoding="utf-8")
TITLE = Title("BRK-0001", "L-bracket 2 mm", "PETG", "As printed; deburred", "v0.1.0", "2026-12-23")
SVG = "{http://www.w3.org/2000/svg}"


@pytest.fixture(scope="module")
def brk_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("detail"), SOURCE)


def _compose(built: Built, table: dict[str, Any]) -> Sheet:
    entry = json.loads(built.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    shape = bd.import_step(str(built.step))
    record, defaults = (
        ProjectPartDrawing.model_validate(table),
        ProjectProductDrawing.model_validate(DEFAULTS),
    )
    return compose(shape, entry, record, defaults, TITLE)


@pytest.fixture(scope="module")
def sheet(brk_0001: Built) -> Sheet:
    return _compose(brk_0001, TABLE)


@pytest.fixture(scope="module")
def drawn(brk_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(tmp_path_factory.mktemp("drawn"), "BRK-0001", brk_0001, TABLE, defaults=DEFAULTS)


def _with_detail(**changes: Any) -> dict[str, Any]:
    """The fixture's table with the hole's detail view changed, and the dimension that needs it left out."""
    views = [{**v, **changes} if v["id"] == "detail_hole" else v for v in TABLE["views"]]
    dimensions = [d for d in TABLE["dimensions"] if d["id"] != "hole_diameter_detail"]
    return {**TABLE, "views": views, "dimensions": dimensions}


def _refused(built: Built, table: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(DrawingRefused) as raised:
        _compose(built, table)
    return [(f.code, f.message) for f in raised.value.findings]


def _tampered(sheet: Sheet, **changes: Any) -> Sheet:
    return dataclasses.replace(sheet, **changes)


def _hole(sheet: Sheet) -> DetailView:
    view = sheet.views["detail_hole"]
    assert isinstance(view, DetailView)
    return view


def _without(sheet: Sheet, owner: str, kind: type) -> Sheet:
    return _tampered(
        sheet, annotations=[p for p in sheet.annotations if not (isinstance(p, kind) and p.owner == owner)]
    )


# --- acceptance ---------------------------------------------------------------------------------------------------


def test_the_sheet_has_detail_b_5_to_1_and_the_parent_view_has_its_circle_with_its_letter(
    drawn: dict[str, Any],
) -> None:
    assert drawn["coverage"]["status"] == "pass"
    painted = drawn["output"]["values"]["sheet"]
    assert painted["scale"] == "2:1"
    assert painted["details"] == [
        {"view": "detail_bend", "parent": "front", "feature": "bend_outer", "letter": "A", "scale": "4:1"},
        {"view": "detail_hole", "parent": "top", "feature": "hole", "letter": "B", "scale": "5:1"},
    ]
    assert [(v["id"], v["beside"]) for v in painted["views"]] == [
        ("front", "principal"),
        ("top", "below"),
        ("right", "left"),
        ("detail_bend", "detail"),
        ("detail_hole", "detail"),
    ]
    items = painted["items"]
    assert [
        i["text"]
        for i in items
        if i["kind"] == "text" and i["role"] == "label" and i["owner"] == "detail_hole"
    ] == ["B (5:1)"]
    circle = next(i for i in items if i["kind"] == "circle" and i["owner"] == "detail_hole")
    top = next(v for v in painted["views"] if v["id"] == "top")
    hole = [top["origin_mm"][0] + 2 * 25.0, top["origin_mm"][1]]  # the hole at x 25, y 0, drawn at 2:1
    assert circle["role"] == "detail"
    assert circle["radius_mm"] == 7.2  # 3 mm, 20 % larger, at 2:1
    assert [round(c, 3) for c in circle["centre"]] == [round(c, 3) for c in hole]
    assert [
        i["text"]
        for i in items
        if i["kind"] == "text" and i["role"] == "detail" and i["owner"] == "detail_hole"
    ] == ["B"]


def test_no_sampled_edge_of_the_detail_lies_outside_its_circle(sheet: Sheet) -> None:
    view = _hole(sheet)
    assert view.scale == 5.0
    assert view.sheet_radius == pytest.approx(18.0)  # 3 mm, 20 % larger, at 5:1
    edges = view.visible + view.hidden
    assert len(edges) > 100  # the hole's circle, sampled
    assert max((p - view.centre).length() for s in edges for p in (s.a, s.b)) <= 18.0 + 1e-6
    unclipped = sheet.views["top"]
    assert max((p - unclipped.origin).length() for s in unclipped.visible for p in (s.a, s.b)) > 18.0


def test_the_painted_image_is_clipped_to_the_same_circle(drawn: dict[str, Any], sheet: Sheet) -> None:
    painted = drawn["output"]["values"]["sheet"]
    svg = next(v["svg"] for v in painted["views"] if v["id"] == "detail_hole")
    root = ElementTree.fromstring(svg)  # noqa: S314 - the provider's own reply
    clip = root.find(f"{SVG}defs/{SVG}clipPath")
    assert clip is not None
    circle = clip.find(f"{SVG}circle")
    assert circle is not None
    # the SVG's own units are part mm with y down: the hole at x 25, y 0, and the 3.6 mm circle round it
    assert (circle.get("cx"), circle.get("cy"), circle.get("r")) == ("25", "0", "3.6")
    drawing = [child for child in root if child.tag != f"{SVG}defs"]
    assert [child.get("clip-path") for child in drawing] == [f"url(#{clip.get('id')})"]
    assert root.get("viewBox") == "21.4 -3.6 7.2 7.2"
    view = _hole(sheet)
    parent = sheet.views["top"]
    painted_circle = next(p for p in sheet.annotations if isinstance(p, Circle) and p.owner == "detail_hole")
    assert painted_circle.radius / parent.scale == pytest.approx(3.6)
    assert view.sheet_radius / view.scale == pytest.approx(3.6)


def test_the_details_diameter_reads_6_with_its_extension_lines_1_000_mm_from_it_and_2_000_mm_past(
    sheet: Sheet,
) -> None:
    assert {d.id: d.text for d in sheet.model.dimensions}["hole_diameter_detail"] == "\u23006"
    view = _hole(sheet)
    placed = next(d for d in sheet.dimensions if d.id == "hole_diameter_detail")
    assert placed.view == "detail_hole"
    assert placed.dimension_line is not None
    level = placed.dimension_line.segment.a.y
    measured = set()
    lines = [p for p in sheet.annotations if isinstance(p, Line) and p.owner == "hole_diameter_detail"]
    for extension in (p for p in lines if p.role == "extension"):
        a, b = extension.segment.a, extension.segment.b
        sign = 1.0 if b.y > a.y else -1.0
        measured.add(
            (
                f"{abs(a.x - view.centre.x):.3f}",
                f"{abs(a.y - view.centre.y):.3f}",
                f"{sign * (b.y - level):.3f}",
            )
        )
    # at 5:1 the 6 mm hole is 30 mm across, so the lines leave 15 mm either side of its centre
    assert measured == {("15.000", "1.000", "2.000")}
    assert checks.check_sheet(sheet) == []


def test_a_circle_that_misses_the_feature_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    circle = next(p for p in sheet.annotations if isinstance(p, Circle) and p.owner == "detail_hole")
    moved = dataclasses.replace(circle, centre=circle.centre + Point(7.0, 0.0))
    tampered = _tampered(sheet, annotations=[moved if p is circle else p for p in sheet.annotations])
    assert [(f.code, f.message) for f in detail_checks.check_details(tampered)] == [
        ("detail.boundary", "detail detail_hole: its circle doesn't hold hole")
    ]


def test_a_missing_letter_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    assert [
        (f.code, f.message) for f in detail_checks.check_details(_without(sheet, "detail_hole", Text))
    ] == [
        ("detail.boundary", "detail detail_hole: its letter B is missing from its parent view"),
        ("detail.label", "detail detail_hole: its view has no label reading its letter and scale"),
    ]


def test_a_missing_circle_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    findings = detail_checks.check_details(_without(sheet, "detail_hole", Circle))
    assert [(f.code, f.message) for f in findings] == [
        ("detail.boundary", "detail detail_hole: its circle is missing from its parent view top")
    ]


def test_a_missing_scale_is_refused_as_detail_label(sheet: Sheet) -> None:
    label = next(
        p for p in sheet.annotations if isinstance(p, Text) and p.role == "label" and p.owner == "detail_hole"
    )
    bare = dataclasses.replace(label, text="B")
    tampered = _tampered(sheet, annotations=[bare if p is label else p for p in sheet.annotations])
    assert [(f.code, f.message) for f in detail_checks.check_details(tampered)] == [
        ("detail.label", "detail detail_hole: its view has no label reading its letter and scale")
    ]
    assert [f.code for f in checks.check_sheet(tampered)] == ["detail.label"]


def test_a_label_that_reads_another_scale_than_the_view_is_refused(sheet: Sheet) -> None:
    label = next(
        p for p in sheet.annotations if isinstance(p, Text) and p.role == "label" and p.owner == "detail_hole"
    )
    wrong = dataclasses.replace(label, text="B (4:1)")
    tampered = _tampered(sheet, annotations=[wrong if p is label else p for p in sheet.annotations])
    assert [(f.code, f.message) for f in detail_checks.check_details(tampered)] == [
        ("detail.label", "detail detail_hole: its label reads 4:1, but the view is drawn at 5")
    ]


def test_a_detail_whose_record_states_no_scale_is_refused_as_detail_label(brk_0001: Built) -> None:
    views = [
        {k: v for k, v in view.items() if k != "scale"} if view["id"] == "detail_hole" else view
        for view in TABLE["views"]
    ]
    dimensions = [d for d in TABLE["dimensions"] if d["id"] != "hole_diameter_detail"]
    assert _refused(brk_0001, {**TABLE, "views": views, "dimensions": dimensions}) == [
        ("detail.label", "detail detail_hole: it states no scale, so its label can't read one")
    ]


def test_an_edge_outside_the_circle_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    view = _hole(sheet)
    stray = Segment(view.centre, view.centre + Point(view.sheet_radius + 1.0, 0.0))
    tampered = _tampered(
        sheet, views={**sheet.views, "detail_hole": dataclasses.replace(view, visible=(*view.visible, stray))}
    )
    assert [(f.code, f.message) for f in detail_checks.check_details(tampered)] == [
        ("detail.boundary", "detail detail_hole: 1 of its edges lie outside its circle")
    ]


def test_an_image_that_is_not_clipped_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    view = _hole(sheet)
    svg = view.svg.replace(' clip-path="url(#detail_clip)"', "")
    tampered = _tampered(sheet, views={**sheet.views, "detail_hole": dataclasses.replace(view, svg=svg)})
    assert [(f.code, f.message) for f in detail_checks.check_details(tampered)] == [
        ("detail.boundary", "detail detail_hole: its image isn't clipped to its circle")
    ]


def test_a_detail_of_a_feature_that_features_json_lacks_is_refused_as_feature_unknown(
    brk_0001: Built, tmp_path: Path
) -> None:
    result = draw(tmp_path, "BRK-0001", brk_0001, _with_detail(feature="no_such_hole"), defaults=DEFAULTS)
    assert refusal(result) == [
        ("drawing.feature_unknown", "feature no_such_hole: features.json names no such feature of the part")
    ]


# --- what the sheet doesn't draw yet -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"scale": "2:1"}, "detail detail_hole: scale 2:1 doesn't enlarge the sheet's scale"),
        ({"scale": "auto"}, "detail detail_hole: scale auto: the sheet draws a stated scale"),
        (
            {"feature": "base_bottom_face"},
            "detail detail_hole: no view draws base_bottom_face as a round feature seen along its axis",
        ),
    ],
)
def test_a_detail_the_sheet_doesn_t_draw_is_refused_as_unsupported(
    brk_0001: Built, changes: dict[str, str], message: str
) -> None:
    assert _refused(brk_0001, _with_detail(**changes)) == [("drawing.unsupported", message)]


def test_a_detail_whose_clipped_svg_passes_the_view_bound_is_refused_as_over_budget(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(detail, "MAX_SVG_BYTES", 500)
    assert _refused(brk_0001, TABLE)[0] == (
        "drawing.over_budget",
        "detail detail_bend: its SVG is over 500 bytes",
    )
