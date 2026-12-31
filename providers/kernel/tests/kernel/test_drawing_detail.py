# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Detail views on part sheets (design-v8.7 §10 Part sheets, Detail views; §14 M4.14; bead bhn-hdcaj.14).

``bracket-sheet-detail`` (``tests/fixtures/bracket-sheet-detail``) is ``bracket-sheet`` with two detail views on
BRK-0001's sheet: A, the outer bend R4 at 4:1, and B, the 6 mm hole at 5:1, whose own diameter is drawn in the
detail. The sheet's painted list, the refusal of an unknown feature and the findings of the sheet's own checks come
through ``draw_sheet`` on the real provider; the geometry of the views and the negative cases of the two detail
checks (``detail.boundary``, ``detail.label``), which change the painted primitives, run in process on the same STEP.
The module builds the part and draws the sheet once; two blocks, built on their own, hold a blind hole behind a
coaxial hole's rim and two holes whose detail circles cross. The provider takes a few seconds, so these run in the
kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from provider_driver import provider
from repo_support import CHECKOUT
from test_drawing import SUITE, Built, _build, _ref, _staged, draw, refusal
from test_drawing import TITLE as TITLE_BLOCK

if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import json  # noqa: E402
import re  # noqa: E402

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks, detail, detail_checks, detail_draw  # noqa: E402
from benchhand_kernel.drawing import compose as compose_module  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.detail import DetailView  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused, Finding  # noqa: E402
from benchhand_kernel.drawing.geometry import Box, Point, Segment  # noqa: E402
from benchhand_kernel.drawing.layout import LeaderPlace, OnSize, diameter_with_frames  # noqa: E402
from benchhand_kernel.drawing.primitives import Circle, Line, Polygon, Text  # noqa: E402
from benchhand_kernel.drawing.resolved import AxisFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402
from benchhand_provider import framing  # noqa: E402

PROJECT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet-detail"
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
    return compose(shape, entry, Asked(record, defaults), TITLE)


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
    letter = [
        p
        for p in sheet.annotations
        if isinstance(p, Text) and p.role == "detail" and p.owner == "detail_hole"
    ]
    assert [p.text for p in letter] == ["B"]
    tampered = _tampered(sheet, annotations=[p for p in sheet.annotations if p not in letter])
    assert [(f.code, f.message) for f in checks.check_sheet(tampered)] == [
        ("detail.boundary", "detail detail_hole: its letter B is missing from its parent view")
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
    monkeypatch.setattr(detail_draw, "MAX_SVG_BYTES", 500)
    assert _refused(brk_0001, TABLE)[0] == (
        "drawing.over_budget",
        "detail detail_bend: its SVG is over 500 bytes",
    )


def test_the_crop_keeps_the_chord_of_an_edge_that_crosses_the_circle_with_both_ends_outside() -> None:
    centre, radius = Point(10.0, 20.0), 5.0
    chord = detail.clip_segment(Segment(Point(0.0, 23.0), Point(20.0, 23.0)), centre, radius)
    assert chord is not None
    assert (round(chord.a.x, 9), round(chord.a.y, 9), round(chord.b.x, 9), round(chord.b.y, 9)) == (
        6.0,
        23.0,
        14.0,
        23.0,
    )  # 3 mm below the centre the 5 mm circle is 8 mm wide
    assert [round((p - centre).length(), 9) for p in (chord.a, chord.b)] == [radius, radius]
    assert detail.clip_segment(Segment(Point(0.0, 26.0), Point(20.0, 26.0)), centre, radius) is None


# --- review round 1 (PR #1059) -------------------------------------------------------------------------------------


def _with_views(**renamed: str) -> dict[str, Any]:
    """The fixture's table with view ids renamed, old to new; a dimension of presentation detail keeps its feature."""
    return {**TABLE, "views": [{**v, "id": renamed.get(v["id"], v["id"])} for v in TABLE["views"]]}


@pytest.mark.parametrize(
    ("renamed", "message"),
    [
        ({"detail_bend": "detail_hole"}, "views: id detail_hole names 2 views; each view needs its own id"),
        ({"detail_bend": "top"}, "views: id top names 2 views; each view needs its own id"),
    ],
)
def test_a_view_id_that_two_views_share_is_refused_with_no_sheet(
    brk_0001: Built, tmp_path: Path, renamed: dict[str, str], message: str
) -> None:
    result = draw(tmp_path, "BRK-0001", brk_0001, _with_views(**renamed), defaults=DEFAULTS)
    assert refusal(result) == [("drawing.table_invalid", message)]


def test_a_detail_id_longer_than_the_sheet_s_ids_is_refused_before_the_sheet_is_drawn(
    brk_0001: Built,
) -> None:
    long = "detail_" + "x" * 58  # 65 characters: a record id, but past drawing/sheet's 64
    assert _refused(brk_0001, _with_detail(id=long)) == [
        ("drawing.unsupported", f"view {long}: its id is longer than the sheet's 64 characters")
    ]


def test_an_svg_crop_at_another_scale_than_the_label_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    view = _hole(sheet)
    assert 'viewBox="21.4 -3.6 7.2 7.2"' in view.svg
    halved = view.svg.replace('viewBox="21.4 -3.6 7.2 7.2"', 'viewBox="17.8 -7.2 14.4 14.4"')
    tampered = _tampered(sheet, views={**sheet.views, "detail_hole": dataclasses.replace(view, svg=halved)})
    assert [(f.code, f.message) for f in checks.check_sheet(tampered)] == [
        ("detail.boundary", "detail detail_hole: its image isn't cropped to its circle's box")
    ]


def test_a_boundary_larger_than_the_parent_s_circle_is_refused_as_detail_boundary(sheet: Sheet) -> None:
    view = _hole(sheet)
    head = 'width="36mm" height="36mm" viewBox="21.4 -3.6 7.2 7.2"'
    assert head in view.svg and '<circle cx="25" cy="0" r="3.6"/>' in view.svg
    svg = view.svg.replace(head, 'width="54mm" height="54mm" viewBox="19.6 -5.4 10.8 10.8"').replace(
        '<circle cx="25" cy="0" r="3.6"/>', '<circle cx="25" cy="0" r="5.4"/>'
    )
    larger = dataclasses.replace(
        view, bound=dataclasses.replace(view.bound, radius=5.4), svg=svg, svg_box=view.svg_box.grown(9.0)
    )
    tampered = _tampered(sheet, views={**sheet.views, "detail_hole": larger})
    assert [(f.code, f.message) for f in detail_checks.check_details(tampered)] == [
        (
            "detail.boundary",
            "detail detail_hole: its boundary isn't the circle round hole in its parent view top",
        )
    ]


def test_two_detail_labels_painted_at_each_other_s_view_are_refused_as_detail_label(sheet: Sheet) -> None:
    labels = {p.owner: p for p in sheet.annotations if isinstance(p, Text) and p.role == "label"}
    assert [labels[k].text for k in ("detail_bend", "detail_hole")] == ["A (4:1)", "B (5:1)"]
    a, b = labels["detail_bend"], labels["detail_hole"]
    swapped = {a: dataclasses.replace(a, box=b.box), b: dataclasses.replace(b, box=a.box)}
    tampered = _tampered(sheet, annotations=[swapped.get(p, p) for p in sheet.annotations])
    assert [(f.code, f.message) for f in checks.check_sheet(tampered)] == [
        ("detail.label", "detail detail_bend: its label isn't painted beside its view"),
        ("detail.label", "detail detail_hole: its label isn't painted beside its view"),
    ]


def test_a_diameter_drawn_only_in_its_detail_keeps_the_ordinary_views_centre_lines(
    brk_0001: Built, tmp_path: Path
) -> None:
    hole = next(d for d in TABLE["dimensions"] if d["id"] == "hole_diameter_detail")
    table = {**TABLE, "dimensions": [hole], "features": {"hole": {"size": "general"}}}
    table.pop("geometric_tolerances")
    result = draw(tmp_path, "BRK-0001", brk_0001, table, defaults=DEFAULTS)
    assert result["coverage"] == {"status": "pass"}
    painted = result["output"]["values"]["sheet"]
    items = painted["items"]
    values = [i for i in items if i["kind"] == "text" and i["role"] == "value" and i["text"] == "\u23006"]
    assert [i["owner"] for i in values] == ["hole_diameter_detail"]
    centre = [
        i for i in items if i["kind"] == "line" and i["role"] == "centre" and i["owner"] == "centre_hole"
    ]
    top = next(v for v in painted["views"] if v["id"] == "top")
    at = [top["origin_mm"][0] + 2 * 25.0, top["origin_mm"][1]]  # the hole at x 25, y 0, drawn at 2:1
    crossed = [
        i for i in centre if [round((a + b) / 2, 3) for a, b in zip(i["a"], i["b"], strict=True)] == at
    ]
    # crossed in the top view and in the detail; along the axis in the front and right views
    assert (len(centre), len(crossed)) == (6, 2)


def test_a_frame_on_a_feature_whose_only_diameter_is_in_its_detail_goes_beneath_that_diameter(
    brk_0001: Built, tmp_path: Path
) -> None:
    table = {**TABLE, "dimensions": [d for d in TABLE["dimensions"] if d["id"] != "hole_diameter"]}
    result = draw(tmp_path, "BRK-0001", brk_0001, table, defaults=DEFAULTS)
    assert result["coverage"] == {"status": "pass"}
    items = result["output"]["values"]["sheet"]["items"]
    frame = next(
        i for i in items if i["kind"] == "rect" and i["role"] == "frame" and i["owner"] == "hole_position"
    )
    value = next(i for i in items if i["kind"] == "text" and i["role"] == "value" and i["text"] == "\u23006")
    assert value["owner"] == "hole_diameter_detail"
    assert abs(frame["box"]["x0"] - value["box"]["x0"]) <= 0.5
    assert frame["box"]["y0"] > value["box"]["y1"]
    detail_view = next(v for v in result["output"]["values"]["sheet"]["views"] if v["id"] == "detail_hole")
    assert detail_view["box"]["x0"] <= frame["box"]["x0"] <= detail_view["box"]["x1"]


def test_a_refusal_of_a_detail_diameter_no_place_takes_names_each_frame_beneath_it(brk_0001: Built) -> None:
    """The hole's only diameter is its detail's, so its position frames hang beneath it there. With the hole's detail
    stacked above the bend's and ten frames, the stack runs into the bend's detail at every tier, so no place takes
    the diameter: the refusal names each frame beside it (PR #1667 review r1, P2; bead bhn-002ws)."""
    views = sorted(TABLE["views"], key=lambda v: v["id"] == "detail_bend")  # the hole's detail first
    position = next(t for t in TABLE["geometric_tolerances"] if t["id"] == "hole_position")
    frames = [position | {"id": f"hole_position_{n}"} for n in range(10)]
    table = {
        **TABLE,
        "views": views,
        "dimensions": [d for d in TABLE["dimensions"] if d["id"] != "hole_diameter"],
        "geometric_tolerances": frames,
    }
    assert _refused(brk_0001, table) == [
        ("drawing.layout_unplaced", "dimension hole_diameter_detail: no placement passes the overlap lint"),
        *(
            (
                "drawing.layout_unplaced",
                f"tolerance hole_position_{n}: its frame is drawn with dimension hole_diameter_detail, which has "
                "no place",
            )
            for n in range(10)
        ),
    ]


BLOCK = """
import build123d as bd

KERNEL = "build123d"
PARAMS = {{}}


def build(params):
    with bd.BuildPart() as part:
        bd.Box({length}, 20, {height})
{holes}    return part.part


def _face(point, normal):
    return {{"kind": "plane_face", "frame": "assembly_zero",
             "patches": [{{"support_type": "plane", "point_mm": list(point), "normal": list(normal)}}]}}


def _bore(point, normal):
    return {{"kind": "bore", "frame": "assembly_zero",
             "patches": [{{"support_type": "cylinder", "point_mm": list(point), "normal": list(normal)}}]}}


def drawing_features(params, shape):
    return {{
        "front_face": _face(({front_x}, -10.0, 0.0), (0.0, -1.0, 0.0)),
        "top_face": _face(({front_x}, 5.0, {top}), (0.0, 0.0, 1.0)),
        "bottom_face": _face(({front_x}, 5.0, -{top}), (0.0, 0.0, -1.0)),
{bores}    }}
"""


def _block(length: float, height: float, holes: str, bores: str) -> str:
    return BLOCK.format(
        length=length, height=height, top=height / 2, front_x=length / 2 - 2, holes=holes, bores=bores
    )


def _block_table(views: list[dict[str, Any]], dimensions: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "detail",
        "tolerance_policy": "fdm_general",
        "views": [
            {"id": "front", "kind": "orthographic", "normal_to": "front_face"},
            {"id": "top", "kind": "orthographic", "normal_to": "top_face"},
            *views,
        ],
        "dimensions": dimensions,
        "sheet": {"sizes": ["A4", "A3"], "orientation": "landscape", "scale": "2:1"},
    }


def test_the_sheet_s_lint_reads_a_text_on_a_detail_circle_and_two_circles_that_cross(sheet: Sheet) -> None:
    bend = next(p for p in sheet.annotations if isinstance(p, Circle) and p.owner == "detail_bend")
    # down and left of the bend's circle centre the circle runs clear of the part, outside the outer round
    at = bend.centre + Point(-bend.radius, bend.radius).scaled(0.5**0.5)
    stray = Text("x", 1.0, Box(at.x - 0.3, at.y - 0.5, at.x + 0.3, at.y + 0.5), False, "note", "stray")
    assert checks.lint_overlaps(_tampered(sheet, annotations=[*sheet.annotations, stray])) == [
        Finding("overlap.geometry", "text 'x' of stray lies over the view geometry")
    ]
    hole = next(p for p in sheet.annotations if isinstance(p, Circle) and p.owner == "detail_hole")
    across = dataclasses.replace(bend, centre=hole.centre + Point(hole.radius, 0.0))
    tampered = _tampered(sheet, annotations=[across if p is bend else p for p in sheet.annotations])
    assert Finding(
        "overlap.annotation", "the detail circle of detail_hole crosses the detail circle of detail_bend"
    ) in checks.lint_overlaps(tampered)


def _hole_parent(sheet: Sheet) -> tuple[str, str]:
    [view] = [v for v in sheet.views.values() if isinstance(v, DetailView)]
    return view.plan.id, view.parent


COAXIAL = _block(
    30.0,
    10.0,
    "        with bd.Locations((0, 0, 5)):\n            bd.Hole(3, depth=3)\n"
    "        with bd.Locations(bd.Location((0, 0, -5), (180, 0, 0))):\n            bd.Hole(3, depth=3)\n",
    '        "top_hole": _bore((3.0, 0.0, 3.5), (-1.0, 0.0, 0.0)),\n'
    '        "bottom_hole": _bore((3.0, 0.0, -3.5), (-1.0, 0.0, 0.0)),\n',
)


def test_a_detail_of_a_hole_behind_a_coaxial_hole_s_rim_is_drawn_from_the_view_that_sees_it(
    tmp_path: Path,
) -> None:
    built = _build(tmp_path / "build", COAXIAL)
    table = _block_table(
        [
            {"id": "bottom", "kind": "orthographic", "normal_to": "bottom_face"},
            {"id": "detail_bottom", "kind": "detail", "feature": "bottom_hole", "scale": "5:1"},
        ],
        [
            {
                "id": "bottom_diameter",
                "operation": "diameter",
                "features": ["bottom_hole"],
                "presentation": "detail",
            }
        ],
    )
    # the top view draws the top hole's rim on the bottom hole's circle, and sees the bottom hole nowhere
    assert _hole_parent(_compose(built, table)) == ("detail_bottom", "bottom")
    result = draw(tmp_path / "draw", "BRK-0001", built, table, defaults=DEFAULTS)
    assert result["coverage"] == {"status": "pass"}
    painted = result["output"]["values"]["sheet"]
    # the top view draws the top hole's rim on the same circle; only the bottom view sees the bottom hole's own
    assert painted["details"] == [
        {"view": "detail_bottom", "parent": "bottom", "feature": "bottom_hole", "letter": "A", "scale": "5:1"}
    ]
    circle = next(i for i in painted["items"] if i["kind"] == "circle" and i["owner"] == "detail_bottom")
    bottom = next(v for v in painted["views"] if v["id"] == "bottom")
    assert bottom["box"]["y0"] <= circle["centre"][1] <= bottom["box"]["y1"]


# --- an ordinary view's diameter leader: the view that sees the feature's own rim (bhn-hdcaj.32) -------------------

BOTH_VIEWS = [
    {"id": "bottom", "kind": "orthographic", "normal_to": "bottom_face"},
]


def _leader_dimension(feature: str) -> dict[str, Any]:
    return {"id": f"{feature}_diameter", "operation": "diameter", "features": [feature]}


@pytest.fixture(scope="module")
def coaxial(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("coaxial"), COAXIAL)


def _dimension_view(sheet: Sheet, dimension: str) -> str:
    [placed] = [d for d in sheet.dimensions if d.id == dimension]
    return placed.view


def test_a_diameter_of_a_hole_behind_a_coaxial_hole_s_rim_has_its_leader_in_the_view_that_sees_it(
    coaxial: Built,
) -> None:
    """Both holes are on one circle Ø6, in a 10 mm block, 3 mm deep from either face. The top view is listed first and
    draws the top hole's rim on the bottom hole's circle, but sees the bottom hole nowhere."""
    table = _block_table(BOTH_VIEWS, [_leader_dimension("bottom_hole"), _leader_dimension("top_hole")])
    sheet = _compose(coaxial, table)
    assert [(d.id, d.view) for d in sheet.dimensions] == [
        ("bottom_hole_diameter", "bottom"),
        ("top_hole_diameter", "top"),
    ]
    assert checks.check_sheet(sheet) == []


def test_a_diameter_of_a_hole_whose_rim_no_view_sees_is_refused_not_credited_to_the_coaxial_hole(
    coaxial: Built,
) -> None:
    """The sheet has the front and top views only: the top view draws a rim on the bottom hole's circle, but it is the
    top hole's."""
    table = _block_table([], [_leader_dimension("bottom_hole")])
    assert _refused(coaxial, table) == [
        (
            "drawing.layout_unplaced",
            "dimension bottom_hole_diameter: no view draws bottom_hole's own rim, so no leader can end on it",
        )
    ]


def _annotation_moved(sheet: Sheet, owner: str, by: Point) -> Sheet:
    """The sheet with each primitive of one annotation moved by ``by``."""

    def move(p: Any) -> Any:
        if isinstance(p, Line):
            return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
        if isinstance(p, Polygon):
            return dataclasses.replace(p, points=tuple(q + by for q in p.points))
        box = p.box
        return dataclasses.replace(p, box=Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y))

    return _tampered(sheet, annotations=[move(p) if p.owner == owner else p for p in sheet.annotations])


def test_a_leader_painted_on_the_coaxial_hole_s_rim_does_not_reach_the_hole_the_view_does_not_see(
    coaxial: Built,
) -> None:
    sheet = _compose(coaxial, _block_table(BOTH_VIEWS, [_leader_dimension("bottom_hole")]))
    assert _dimension_view(sheet, "bottom_hole_diameter") == "bottom"
    feature = sheet.features["bottom_hole"]
    below, top = sheet.views["bottom"], sheet.views["top"]
    # the leader moved to where the top view draws the top hole's rim on the same circle
    moved = _annotation_moved(
        sheet, "bottom_hole_diameter", top.to_sheet(feature.point) - below.to_sheet(feature.point)
    )
    assert [(f.code, f.message) for f in checks.check_sheet(moved)] == [
        (
            "drawing.characteristic_missing",
            "dimension bottom_hole_diameter: its painted lines don't reach bottom_hole",
        )
    ]


THIN_WEB = _block(
    30.0,
    10.0,
    "        with bd.Locations((0, 0, 5)):\n            bd.Hole(3, depth=4.99975)\n"
    "        with bd.Locations(bd.Location((0, 0, -5), (180, 0, 0))):\n            bd.Hole(3, depth=4.99975)\n",
    '        "top_hole": _bore((3.0, 0.0, 2.5), (-1.0, 0.0, 0.0)),\n'
    '        "bottom_hole": _bore((3.0, 0.0, -2.5), (-1.0, 0.0, 0.0)),\n',
)


@pytest.fixture(scope="module")
def thin_web(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("thin_web"), THIN_WEB)


@pytest.mark.parametrize("operation", ["diameter", "radius"])
def test_a_thin_web_does_not_expose_the_opposite_blind_bore(thin_web: Built, operation: str) -> None:
    """Two Ø6 blind bores, 4.99975 mm deep from either face of a 10 mm block, leave a 0.0005 mm web between their
    floors: the top view sees the top bore's floor on the bottom bore's circle, and the web hides the bottom bore."""
    dimension = {"id": f"bottom_hole_{operation}", "operation": operation, "features": ["bottom_hole"]}
    assert _refused(thin_web, _block_table([], [dimension])) == [
        (
            "drawing.layout_unplaced",
            f"dimension bottom_hole_{operation}: no view draws bottom_hole's own rim, so no leader can end on it",
        )
    ]
    sheet = _compose(thin_web, _block_table(BOTH_VIEWS, [dimension]))
    assert _dimension_view(sheet, f"bottom_hole_{operation}") == "bottom"
    assert checks.check_sheet(sheet) == []


HALF_MASKED = _block(
    30.0,
    10.0,
    # the rear bore opens on the top face; a plate 3 mm above it covers model x >= 0, on a rib at the back, with a
    # Ø6 counterbore 1 mm deep over a Ø4 opening on the rear bore's axis
    "        with bd.Locations((0, 0, 5)):\n            bd.Hole(3, depth=3)\n"
    "        with bd.Locations((7.5, 9, 6.5)):\n            bd.Box(15, 2, 3)\n"
    "        with bd.Locations((7.5, 0, 9)):\n            bd.Box(15, 20, 2)\n"
    "        with bd.Locations((0, 0, 10)):\n            bd.CounterBoreHole(2, 3, 1, depth=2)\n",
    '        "rear_hole": _bore((3.0, 0.0, 3.5), (-1.0, 0.0, 0.0)),\n'
    '        "plate_counterbore": _bore((3.0, 0.0, 9.5), (-1.0, 0.0, 0.0)),\n',
)


@pytest.fixture(scope="module")
def half_masked(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("half_masked"), HALF_MASKED)


def _leader_at(sheet: Sheet, owner: str, place: LeaderPlace) -> Sheet:
    """The sheet with the owner's painted diameter drawn again at ``place``."""
    [dimension] = [d for d in sheet.model.dimensions if d.id == owner]
    feature = sheet.features[dimension.features[0]]
    assert isinstance(feature, AxisFeature)
    drawn = diameter_with_frames(dimension, place, sheet.views[place.view], feature, OnSize()).primitives
    return _tampered(sheet, annotations=[p for p in sheet.annotations if p.owner != owner] + drawn)


def test_an_exposed_arc_does_not_credit_a_leader_on_the_masked_arc(half_masked: Built) -> None:
    """The top view draws the Ø6 circle whole: the rear bore's own rim on the left half, where it is exposed, and the
    plate's counterbore rim on the right half, over the rear rim it masks. Only a leader on the left half is on the
    rear bore's own rim."""
    sheet = _compose(half_masked, _block_table([], [_leader_dimension("rear_hole")]))
    [placed] = [p for p in sheet.annotations if isinstance(p, Polygon) and p.owner == "rear_hole_diameter"]
    top, feature = sheet.views["top"], sheet.features["rear_hole"]
    assert _dimension_view(sheet, "rear_hole_diameter") == "top"
    assert placed.points[0].x < top.to_sheet(feature.point).x  # the arrow is on the exposed half
    assert checks.reconcile(sheet) == []
    masked = _leader_at(sheet, "rear_hole_diameter", LeaderPlace("top", 60.0, 32.0))
    assert [(f.code, f.message) for f in checks.reconcile(masked)] == [
        (
            "drawing.characteristic_missing",
            "dimension rear_hole_diameter: its painted lines don't reach rear_hole",
        )
    ]
    assert checks.reconcile(_leader_at(sheet, "rear_hole_diameter", LeaderPlace("top", 120.0, 32.0))) == []


def test_a_leader_on_the_circle_where_a_half_counterbore_has_no_face_does_not_reach_it(
    half_masked: Built,
) -> None:
    """The plate's counterbore is half a cylinder, on model x >= 0. On the left half the top view draws the rear
    bore's rim on the same circle, and nothing of the plate is in the way: a leader there is on no rim of the
    counterbore's."""
    dimension = {"id": "counterbore_radius", "operation": "radius", "features": ["plate_counterbore"]}
    sheet = _compose(half_masked, _block_table([], [dimension]))
    [placed] = [p for p in sheet.annotations if isinstance(p, Polygon) and p.owner == "counterbore_radius"]
    top, feature = sheet.views["top"], sheet.features["plate_counterbore"]
    assert _dimension_view(sheet, "counterbore_radius") == "top"
    assert placed.points[0].x > top.to_sheet(feature.point).x
    assert checks.reconcile(sheet) == []
    assert [
        (f.code, f.message)
        for f in checks.reconcile(_leader_at(sheet, "counterbore_radius", LeaderPlace("top", 120.0, 32.0)))
    ] == [
        (
            "drawing.characteristic_missing",
            "dimension counterbore_radius: its painted lines don't reach plate_counterbore",
        )
    ]


def test_the_rims_are_probed_for_the_leader_targets_only_and_within_the_sheet_s_budget(
    coaxial: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bottom hole has a feature intent and no leader: only the top hole's rim is probed, at each of the twelve
    leader angles in the top and bottom views, 24 probes. A budget one short refuses the sheet before any probe."""
    table = {
        **_block_table(BOTH_VIEWS, [_leader_dimension("top_hole")]),
        "features": {"bottom_hole": {"presentation": "auto"}},
    }
    monkeypatch.setattr(detail_draw, "MAX_RIM_PROBES", 24)
    assert _dimension_view(_compose(coaxial, table), "top_hole_diameter") == "top"

    def probed(*_: Any) -> bool:
        raise AssertionError("the part was probed")

    monkeypatch.setattr(detail_draw, "MAX_RIM_PROBES", 23)
    monkeypatch.setattr(bd.Shape, "intersect", probed)
    monkeypatch.setattr(bd.Compound, "distance_to", probed)  # the faces of the part, which a rim test probes
    assert _refused(coaxial, table) == [
        ("drawing.over_budget", "the sheet's rim tests make 24 probes of the part; a sheet makes 23")
    ]


TWO_HOLES = _block(
    40.0,
    4.0,
    "        with bd.Locations((-3.25, 0, 2), (3.25, 0, 2)):\n            bd.Hole(3)\n",
    '        "hole_a": _bore((-6.25, 0.0, 0.0), (1.0, 0.0, 0.0)),\n'
    '        "hole_b": _bore((6.25, 0.0, 0.0), (-1.0, 0.0, 0.0)),\n',
)


def test_two_detail_circles_that_cross_are_refused_though_their_holes_are_apart(tmp_path: Path) -> None:
    built = _build(tmp_path / "build", TWO_HOLES)
    table = _block_table(
        [
            {"id": "detail_a", "kind": "detail", "feature": "hole_a", "scale": "5:1"},
            {"id": "detail_b", "kind": "detail", "feature": "hole_b", "scale": "5:1"},
        ],
        [],
    )
    del table["dimensions"]
    result = draw(tmp_path / "draw", "BRK-0001", built, table, defaults=DEFAULTS)
    assert refusal(result) == [
        ("drawing.layout_unplaced", "detail detail_b: its circle crosses the circle of detail detail_a")
    ]


def test_a_sheet_whose_view_svgs_pass_the_reply_s_budget_is_refused_before_layout(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unplaced(*_: Any) -> None:
        raise AssertionError("the placer ran")

    monkeypatch.setattr(compose_module, "MAX_SVG_JSON_BYTES", 1000)
    monkeypatch.setattr(compose_module, "place", unplaced)
    [(code, message)] = _refused(brk_0001, TABLE)
    assert code == "drawing.over_budget"
    assert message.startswith("the views' SVGs take ") and message.endswith(
        " bytes of the reply; a sheet holds 1000"
    )


# --- round 2: a rim within the check tolerance, a part far from the origin, the negotiated message limit ------------

STEPPED = _block(
    30.0,
    10.0,
    "        with bd.Locations((0, 0, 5)):\n            bd.Hole(3.001, depth=5)\n"
    "        with bd.Locations(bd.Location((0, 0, -5), (180, 0, 0))):\n            bd.Hole(3, depth=5)\n",
    '        "upper_hole": _bore((3.001, 0.0, 2.5), (-1.0, 0.0, 0.0)),\n'
    '        "lower_hole": _bore((3.0, 0.0, -2.5), (-1.0, 0.0, 0.0)),\n',
)


def test_a_detail_of_a_bore_whose_rim_hides_behind_a_step_narrower_than_the_check_tolerance_is_drawn_from_its_own_side(
    tmp_path: Path,
) -> None:
    built = _build(tmp_path / "build", STEPPED)
    table = _block_table(
        [{"id": "detail_upper", "kind": "detail", "feature": "upper_hole", "scale": "5:1"}],
        [
            {
                "id": "upper_diameter",
                "operation": "diameter",
                "features": ["upper_hole"],
                "presentation": "detail",
            }
        ],
    )
    front, top, detail_view = table["views"]
    table["views"] = [
        front,
        {"id": "bottom", "kind": "orthographic", "normal_to": "bottom_face"},
        top,
        detail_view,
    ]
    # the bottom view, listed first, draws the Ø6 bore's rim within 0.01 mm of the Ø6.002 bore's circle, and the
    # Ø6.002 bore's own rim at the step faces the top: from below the 0.001 mm step hides it
    assert _hole_parent(_compose(built, table)) == ("detail_upper", "top")


TRANSLATED = (
    SOURCE
    + """

OFFSET = (1234.567894999, -98.765432123, 456.789123457)
_at_origin, _features_at_origin = build, drawing_features


def build(params):
    return _at_origin(params).moved(bd.Location(OFFSET))


def _moved(point):
    return [a + b for a, b in zip(point, OFFSET)]


def drawing_features(params, shape):
    found = _features_at_origin(params, shape)
    for feature in found.values():
        for patch in feature["patches"]:
            patch["point_mm"] = _moved(patch["point_mm"])
        for anchor in feature.get("anchors", {}).values():
            anchor["point_mm"] = _moved(anchor["point_mm"])
    return found
"""
)


def test_the_fixture_moved_far_from_the_origin_passes_with_its_clip_circle_read_as_written(
    tmp_path: Path,
) -> None:
    built = _build(tmp_path / "build", TRANSLATED)
    result = draw(tmp_path / "draw", "BRK-0001", built, TABLE, defaults=DEFAULTS)
    assert result["coverage"] == {"status": "pass"}
    painted = result["output"]["values"]["sheet"]
    assert [d["view"] for d in painted["details"]] == ["detail_bend", "detail_hole"]
    sheet = _compose(built, TABLE)
    view = _hole(sheet)
    circle = ElementTree.fromstring(view.svg).find(f".//{SVG}clipPath/{SVG}circle")
    assert circle is not None
    # nine significant digits put the clip circle within 1e-5 mm of the bound, but not within the 1e-6 mm check
    clip = (float(circle.get("cx", "")), float(circle.get("cy", "")), float(circle.get("r", "")))
    exact = (view.bound.u, -view.bound.v, view.bound.radius)
    assert max(abs(a - b) for a, b in zip(clip, exact, strict=True)) > 1e-6
    assert detail_checks.check_details(sheet) == []


PLATE = _block(
    60.0,
    4.0,
    "        with bd.Locations((-22, -6, 2)):\n            bd.Hole(1)\n"
    "        with bd.BuildSketch(bd.Plane.XY.offset(2)):\n            bd.RegularPolygon(6, 400)\n"
    "        bd.extrude(amount=-1, mode=bd.Mode.SUBTRACT)\n",
    '        "hole": _bore((-23.0, -6.0, 0.0), (1.0, 0.0, 0.0)),\n',
)
LEAST_MESSAGE_BYTES = 65536  # provider/protocol's least maxMessageBytes


def test_a_reply_past_the_negotiated_message_limit_is_refused_as_over_budget(tmp_path: Path) -> None:
    # a plate with a hole in a detail and a pocket of 400 sides, whose sheet fits the default limit, not the least
    (tmp_path / "project").mkdir()
    built = _staged(_build(tmp_path / "build", PLATE), tmp_path / "project")
    table = _block_table([{"id": "detail_hole", "kind": "detail", "feature": "hole", "scale": "5:1"}], [])
    del table["dimensions"]
    request = {
        "operation": "draw_sheet",
        "pn": "BRK-0001",
        "step": _ref(built.step),
        "features": _ref(built.features),
        "drawing": table,
        "defaults": DEFAULTS,
        "title_block": TITLE_BLOCK,
    }
    (tmp_path / "tmp").mkdir()
    with provider(tmp_path, tmp_path / "tmp", limit=LEAST_MESSAGE_BYTES) as host:
        assert host.initialized.result["limits"]["maxMessageBytes"] == LEAST_MESSAGE_BYTES
        result = host.inspect(tmp_path / "out", request).result
    [(code, message)] = refusal(result)
    assert code == "drawing.over_budget"
    match = re.fullmatch(r"the reply takes (\d+) bytes; a draw_sheet reply holds (\d+)", message)
    assert match is not None
    assert LEAST_MESSAGE_BYTES < int(match.group(1)) < framing.DEFAULT_MAX_MESSAGE_BYTES - 4096
    assert int(match.group(2)) == LEAST_MESSAGE_BYTES - 4096


@pytest.mark.parametrize("role", ["detail", "label"])
def test_a_detail_s_letter_or_label_over_a_text_of_a_dimension_of_the_same_id_is_an_overlap(
    sheet: Sheet, role: str
) -> None:
    """A drawing keeps its view ids and its dimension ids apart, so a dimension may be named ``detail_hole`` as the
    detail view is: the detail's letter and label are still another annotation's, for the lint and the placer."""
    [own] = [
        p for p in sheet.annotations if isinstance(p, Text) and p.role == role and p.owner == "detail_hole"
    ]
    value = dataclasses.replace(own, role="value")
    findings = checks.lint_overlaps(_tampered(sheet, annotations=[*sheet.annotations, value]))
    assert "overlap.annotation" in [f.code for f in findings]
