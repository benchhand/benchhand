# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Section views on part sheets (design-v8.7 §10 Part sheets, Section views [O24]; bead bhn-hdcaj.13, M4.13):
``draw_sheet`` on kernel-build123d against ``bracket-sheet-section``, ``bracket-sheet`` with a section view through
the 6 mm hole's axis (``tests/fixtures/bracket-sheet-section``, whose ``part.toml`` files replace ``bracket-sheet``'s
and whose model, defaults and CadQuery build are ``bracket-sheet``'s).

BRK-0001 is built through the provider and drawn over the protocol, as ``test_drawing.py`` does; the checks' negative
cases change the painted primitives of the same sheet composed in process. The kernel-free cases of the lining and the
marks are ``tests/unit/test_section_hatch.py``. Each test starts a provider or draws a part, a few seconds apiece, so
these run in the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import os
import threading
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import adapters
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.provider.protocol_schema import KernelDrawSheetInput  # noqa: E402
from benchhand_kernel.drawing import (  # noqa: E402
    checks,
    detail,
    detail_draw,
    hatch,
    layout,
    lint,
    resolve,
    section,
    serve,
    views,
)
from benchhand_kernel.drawing import compose as compose_module  # noqa: E402
from benchhand_kernel.drawing.detail import DetailView  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.plan import ViewPlan  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Tag, Text, line  # noqa: E402
from benchhand_kernel.drawing.resolved import Frame, PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.section import Cut, build_section, refuse_over_bounds  # noqa: E402
from benchhand_kernel.drawing.sectionview import fill_primitives  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_provider import Context, framing  # noqa: E402
from benchhand_provider.context import Request  # noqa: E402
from provider_driver import Result, provider  # noqa: E402
from test_drawing import (  # noqa: E402
    BRK_0002,
    DEFAULTS,
    SOURCE,
    TITLE,
    Built,
    _build,
    _ref,
    _staged,
    compose_sheet,
    draw,
    refusal,
)

SECTION_PROJECT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet-section"


def _table(pn: str) -> dict[str, Any]:
    path = SECTION_PROJECT / "parts" / pn / "part.toml"
    return tomllib.loads(path.read_text(encoding="utf-8"))["drawing"]


def _views(table: dict[str, Any], *ids: str) -> dict[str, Any]:
    """``table`` with only the views named ``ids``, each as the table states it."""
    table = copy.deepcopy(table)
    table["views"] = [view for view in table["views"] if view["id"] in ids]
    return table


def _section_view(table: dict[str, Any], **changes: Any) -> dict[str, Any]:
    table = copy.deepcopy(table)
    next(view for view in table["views"] if view["id"] == "section_a").update(changes)
    return table


@pytest.fixture(scope="module")
def brk_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    return _build(tmp_path_factory.mktemp("brk-0001-section"), SOURCE)


@pytest.fixture(scope="module")
def drawn(brk_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """BRK-0001's draw_sheet reply over the protocol."""
    return draw(tmp_path_factory.mktemp("drawn-section"), "BRK-0001", brk_0001, _table("BRK-0001"))


@pytest.fixture(scope="module")
def sheet(brk_0001: Built) -> Sheet:
    return compose_sheet("BRK-0001", brk_0001, _table("BRK-0001"))


def _painted(drawn: dict[str, Any]) -> dict[str, Any]:
    assert drawn["coverage"]["status"] == "pass"
    return drawn["output"]["values"]["sheet"]


def _items(painted: dict[str, Any], role: str) -> list[dict[str, Any]]:
    return [item for item in painted["items"] if item["role"] == role]


def _view(painted: dict[str, Any], view_id: str) -> dict[str, Any]:
    return next(view for view in painted["views"] if view["id"] == view_id)


def test_brk_0001_s_sheet_has_the_section_view_a_a_beside_its_other_views(drawn: dict[str, Any]) -> None:
    painted = _painted(drawn)
    assert [view["id"] for view in painted["views"]] == ["front", "top", "right", "section_a"]
    assert _view(painted, "section_a")["beside"] == "section"
    (section,) = painted["sections"]
    assert (section["view"], section["parent"], section["letter"]) == ("section_a", "top", "A")
    assert section["plane"] == {"origin_mm": [25.0, 0.0, 0.0], "normal": [0.0, -1.0, 0.0]}
    labels = [item["text"] for item in _items(painted, "section") if item["kind"] == "text"]
    assert sorted(labels) == ["A", "A", "A-A"]
    assert painted["page"]["size"] == "A3"


def test_the_planes_line_arrows_and_letters_are_on_the_parent_view(drawn: dict[str, Any]) -> None:
    painted = _painted(drawn)
    top = _view(painted, "top")
    marks = _items(painted, "section")
    y = top["origin_mm"][
        1
    ]  # the plane y = 0 passes through the model origin, which the top view has at y = 0
    lines = [m for m in marks if m["kind"] == "line"]
    assert sorted((m["width_mm"], m.get("dash")) for m in lines) == [
        (0.25, "chain"),
        (0.5, None),
        (0.5, None),
    ]
    assert all(m["a"][1] == y and m["b"][1] == y for m in lines)
    ends = sorted(p[0] for m in lines for p in (m["a"], m["b"]))
    assert (ends[0], ends[-1]) == (top["box"]["x0"] + 0.25 - 8.0, top["box"]["x1"] + 8.0 - 0.25), (
        "past the outline by 8 mm"
    )
    arrows = [m for m in marks if m["kind"] == "polygon"]
    assert [(len(a["points"]), a["filled"]) for a in arrows] == [(3, True), (3, True)]
    assert all(a["points"][0][1] == y - 5.0 for a in arrows), (
        "pointing up the top view, toward +y where the part is kept"
    )
    letters = [m for m in marks if m["kind"] == "text" and m["text"] == "A"]
    assert len(letters) == 2 and all(m["box"]["y1"] < y for m in letters)


def _angle(item: dict[str, Any]) -> float:
    (ax, ay), (bx, by) = item["a"], item["b"]
    return math.degrees(math.atan2(-(by - ay), bx - ax)) % 180.0


def test_each_cut_face_has_one_45_degree_lining_and_none_runs_over_the_hole(drawn: dict[str, Any]) -> None:
    painted = _painted(drawn)
    (section,) = painted["sections"]
    lining = _items(painted, "hatch")
    assert {round(_angle(item), 2) for item in lining} == {45.0}
    assert len(section["faces"]) == 2 and all(len(face["loops"]) == 1 for face in section["faces"])
    origin = _view(painted, "section_a")["origin_mm"]
    hole = (origin[0] + 2.0 * 22.0, origin[0] + 2.0 * 28.0)  # the 6 mm hole at x 25, at 2:1, on the cut face
    spans = [sorted((item["a"][0], item["b"][0])) for item in lining]
    assert not any(low < hole[1] - 0.01 and high > hole[0] + 0.01 for low, high in spans), (
        "no line over the hole"
    )
    left = [s for s in spans if s[1] <= hole[0] + 0.01]
    right = [s for s in spans if s[0] >= hole[1] - 0.01]
    assert left and right and len(left) + len(right) == len(lining), "a lining on each side of the hole"


def test_the_section_has_no_hidden_edges(sheet: Sheet, drawn: dict[str, Any]) -> None:
    (cut,) = sheet.sections
    assert cut.view.hidden == ()
    assert cut.view.visible
    svg = _view(_painted(drawn), "section_a")["svg"]
    assert "stroke-dasharray" not in svg and 'class="hidden"' not in svg


FRONT = ViewPlan("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "principal")
TOP = ViewPlan("top", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), "below")


def test_a_bore_behind_the_cut_is_hidden_in_the_kept_side_and_left_out_of_the_section() -> None:
    """A block with a blind bore into its rear face, cut at y = 0 and seen from -y: the bore lies behind the material
    the cut leaves, so the kept side's own projection has hidden edges, and the section draws none of them."""
    block = bd.Box(40, 20, 20) - bd.Pos(10, 7.5, 0) * bd.Rot(90, 0, 0) * bd.Cylinder(3, 5)
    cut = Cut((0.0, 0.0, 0.0), (0.0, -1.0, 0.0), TOP, FRONT)
    plane = bd.Plane(origin=cut.origin, z_dir=cut.normal)
    kept, _ = section.split(block, plane, "section_a", cut.normal)
    plan = section.section_plan("section_a", cut.normal, FRONT)
    raw = views.draw_view(kept, plan, 1.0)
    assert raw.hidden, "the kept side's projection hides the bore"
    drawn = build_section(block, _Record("section_a"), "A", cut, 1.0)
    assert drawn.view.hidden == ()
    assert len(drawn.view.visible) < len(raw.visible) + len(raw.hidden)
    assert "stroke-dasharray" not in drawn.view.svg


def test_brk_0002_s_section_equals_brk_0001_s_within_0_005_mm(sheet: Sheet, tmp_path: Path) -> None:
    """The CadQuery bracket's AP242, read by build123d, gives the same section: its edges, its cut faces' loops and
    its lining lie on the other's both ways, relative to each section view's model origin."""
    other = compose_sheet("BRK-0002", BRK_0002, _table("BRK-0002"))
    (a,), (b,) = sheet.sections, other.sections
    assert (b.id, b.letter, b.parent) == (a.id, a.letter, a.parent)
    assert len(a.faces) == len(b.faces) == 2

    def along(segment: Segment) -> list[Point]:
        return [segment.a + (segment.b - segment.a).scaled(t / 4) for t in range(5)]

    def apart(first: list[Segment], second: list[Segment]) -> float:
        """The farthest that a point along a segment of ``first``, its ends and three between, lies from
        ``second``."""
        return max(
            min(distance_to_segment(p, s) for s in second) for first_s in first for p in along(first_s)
        )

    def loops(section: Any) -> list[Segment]:
        shift = Point(0.0, 0.0) - section.view.origin
        out = []
        for face in section.faces:
            for loop in face:
                points = [p + shift for p in loop]
                out += [Segment(p, q) for p, q in zip(points, (*points[1:], points[0]), strict=True)]
        return out

    def edges(section: Any) -> list[Segment]:
        shift = Point(0.0, 0.0) - section.view.origin
        return [Segment(s.a + shift, s.b + shift) for s in section.view.visible]

    def lining(section: Sheet, owner: str) -> list[Segment]:
        shift = Point(0.0, 0.0) - section.sections[0].view.origin
        return [
            Segment(p.segment.a + shift, p.segment.b + shift)
            for p in section.annotations
            if isinstance(p, Line) and p.role == "hatch" and p.owner == owner
        ]

    for first, second in ((edges(a), edges(b)), (loops(a), loops(b))):
        assert max(apart(first, second), apart(second, first)) <= 0.005
    assert (
        max(apart(lining(sheet, a.id), lining(other, b.id)), apart(lining(other, b.id), lining(sheet, a.id)))
        <= 0.005
    )
    assert len(lining(sheet, a.id)) == len(lining(other, b.id))


def _reply(tmp_path: Path, built: Built, table: dict[str, Any]) -> Result:
    """One draw_sheet request through a fresh kernel-build123d, as ``test_drawing.draw`` sends it, with its raw
    reply."""
    (tmp_path / "project").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    staged = _staged(built, tmp_path / "project")
    request = {
        "operation": "draw_sheet",
        "pn": "BRK-0001",
        "step": _ref(staged.step),
        "features": _ref(staged.features),
        "drawing": table,
        "defaults": DEFAULTS,
        "title_block": TITLE,
    }
    with provider(tmp_path, tmp_path / "tmp") as host:
        return host.inspect(tmp_path / "out", request)


def test_two_clean_draws_give_the_same_reply_byte_for_byte(brk_0001: Built, tmp_path: Path) -> None:
    """Two fresh providers' replies to the same request, as the bytes each wrote, not as re-serialised JSON."""
    first = _reply(tmp_path / "first", brk_0001, _table("BRK-0001"))
    again = _reply(tmp_path / "again", brk_0001, _table("BRK-0001"))
    assert first.result["coverage"]["status"] == "pass"
    assert first.body and again.body == first.body


def test_the_section_s_primitives_pass_every_check_and_the_overlap_lint_reads_the_hatch(sheet: Sheet) -> None:
    assert checks.check_sheet(sheet) == []
    text = next(
        p for p in sheet.annotations if isinstance(p, Text) and p.role == "value" and p.owner == "length"
    )
    middle = Point((text.box.x0 + text.box.x1) / 2, (text.box.y0 + text.box.y1) / 2)
    stroke = line(middle - Point(2.0, 2.0), middle + Point(2.0, 2.0), 0.25, Tag("hatch", "section_a"))
    over = dataclasses.replace(sheet, annotations=[*sheet.annotations, stroke])
    found = [f for f in checks.lint_overlaps(over) if f.code == "overlap.line"]
    assert found and "text '" in found[0].message and "the hatch line of section_a" in found[0].message
    assert [f for f in checks.lint_overlaps(sheet) if f.code == "overlap.line"] == []


@pytest.mark.parametrize(
    ("role", "points", "owner"),
    [("hatch", 4, "section_a"), ("section", 3, "section_a"), ("section", 3, "length")],
    ids=["solid-hatch", "arrowhead", "arrowhead-of-a-section-named-as-the-dimension"],
)
def test_a_filled_hatch_or_arrowhead_over_a_dimension_text_is_an_overlap(
    sheet: Sheet, role: str, points: int, owner: str
) -> None:
    """A filled polygon, a solid fill's trapezoid or a section's arrowhead, over the middle of a dimension's text; a
    section may share the dimension's id, and its arrowhead is still another annotation's."""
    text = next(
        p for p in sheet.annotations if isinstance(p, Text) and p.role == "value" and p.owner == "length"
    )
    middle = Point((text.box.x0 + text.box.x1) / 2, (text.box.y0 + text.box.y1) / 2)
    corners = [Point(-2.0, -2.0), Point(2.0, -2.0), Point(2.0, 2.0), Point(-2.0, 2.0)][:points]
    fill = Polygon(tuple(middle + c for c in corners), True, 0.05 if role == "hatch" else 0.25, role, owner)
    over = dataclasses.replace(sheet, annotations=[*sheet.annotations, fill])
    found = [f for f in checks.lint_overlaps(over) if f.code.startswith("overlap.")]
    assert [(f.code, f.message) for f in found] == [
        ("overlap.annotation", f"text {text.text!r} of length lies under the {role} fill of {owner}")
    ]
    assert [f for f in checks.lint_overlaps(sheet) if f.code.startswith("overlap.")] == []


def test_a_line_over_the_hole_a_bare_stripe_and_a_dropped_letter_refuse_the_sheet(sheet: Sheet) -> None:
    (section,) = sheet.sections
    hatched = [p for p in sheet.annotations if p.role == "hatch"]
    origin = section.view.origin
    hole_y = origin.y - 2.0 * 1.0  # the base's middle, 1 mm above the model's z = 0 at 2:1
    over = line(
        Point(origin.x + 2 * 22.5, hole_y), Point(origin.x + 2 * 27.5, hole_y), 0.25, Tag("hatch", section.id)
    )
    found = checks.check_sheet(dataclasses.replace(sheet, annotations=[*sheet.annotations, over]))
    assert {f.code for f in found} == {"section.hatch"}
    assert "1 hatch items lie over a hole or outside every cut face" in found[0].message
    bare = [p for p in sheet.annotations if p not in hatched[:5]]
    found = checks.check_sheet(dataclasses.replace(sheet, annotations=bare))
    assert [(f.code, f.message) for f in found] == [
        ("section.hatch", "section section_a: the lining of face 0 leaves 5 stripes bare")
    ]
    letters = [p for p in sheet.annotations if p.role == "section" and isinstance(p, Text) and p.text == "A"]
    found = checks.check_sheet(
        dataclasses.replace(sheet, annotations=[p for p in sheet.annotations if p not in letters])
    )
    assert [f.code for f in found] == ["section.plane_marked"]


def test_a_section_whose_through_references_lie_in_no_one_plane_is_section_undefined(
    brk_0001: Built, tmp_path: Path
) -> None:
    table = _section_view(_table("BRK-0001"), through=["hole", "bend_inner"])
    found = refusal(draw(tmp_path, "BRK-0001", brk_0001, table))
    assert found == [
        ("drawing.section_undefined", "view section_a: its through references lie in no one plane")
    ]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"through": ["base_top_face"]},
            "view section_a: through base_top_face is a plane, and the cutting plane holds axes",
        ),
        (
            {"through": ["hole", "bend_inner"], "normal_axis": "z"},
            "view section_a: a section normal to z passes through the centre of one through reference, not 2",
        ),
    ],
    ids=["a-plane", "normal-axis-with-two-references"],
)
def test_a_section_the_plane_doesnt_fix_is_section_undefined(
    brk_0001: Built, tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    table = _section_view(_table("BRK-0001"), **changes)
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [("drawing.section_undefined", message)]


def test_a_plane_that_shows_edge_on_in_no_view_has_no_parent_and_is_section_undefined(
    brk_0001: Built, tmp_path: Path
) -> None:
    table = _views(_table("BRK-0001"), "front", "section_a")  # the plane y = 0 is parallel to the front view
    found = refusal(draw(tmp_path, "BRK-0001", brk_0001, table))
    assert found == [
        (
            "drawing.section_undefined",
            "view section_a: no view of the sheet shows its cutting plane edge-on, so it has no parent view",
        )
    ]


def test_a_normal_axis_picks_the_plane_through_the_centre_of_its_reference(
    brk_0001: Built, tmp_path: Path
) -> None:
    """The plane normal to x through the hole's centre, the middle of its axis in the 2 mm base, cuts the base across
    the hole, so its parent is the front view."""
    table = _section_view(_table("BRK-0001"), normal_axis="x")
    painted = _painted(draw(tmp_path, "BRK-0001", brk_0001, table))
    (cut,) = painted["sections"]
    assert cut["plane"] == {"origin_mm": [25.0, 0.0, 1.0], "normal": [1.0, 0.0, 0.0]}
    assert cut["parent"] == "front"
    assert {round(_angle(item), 2) for item in _items(painted, "hatch")} <= {45.0, 0.0, 90.0}


def test_a_normal_axis_along_the_hole_cuts_through_its_centre(brk_0001: Built, tmp_path: Path) -> None:
    """``record/drawing``: normal to the axis, through the centre of the one reference. Normal to z through the
    hole's centre is the plane z = 1, half way through the base, seen from above, its cut face round the hole."""
    table = _section_view(_table("BRK-0001"), normal_axis="z")
    painted = _painted(draw(tmp_path, "BRK-0001", brk_0001, table))
    (cut,) = painted["sections"]
    assert cut["plane"] == {"origin_mm": [25.0, 0.0, 1.0], "normal": [0.0, 0.0, 1.0]}
    assert cut["parent"] == "front"
    assert [len(face["loops"]) for face in cut["faces"]] == [2], "the base's section, with the hole in it"


def test_a_normal_axis_through_a_rectangular_face_cuts_through_the_centre_of_its_corners(
    brk_0001: Built, tmp_path: Path
) -> None:
    """For a rectangle, the box round its corners is the box round the face."""
    table = _section_view(_table("BRK-0001"), through=["base_top_face"], normal_axis="x")
    painted = _painted(draw(tmp_path, "BRK-0001", brk_0001, table))
    (cut,) = painted["sections"]
    corners = _corners(brk_0001, "base_top_face")
    middle = [(min(c[i] for c in corners) + max(c[i] for c in corners)) / 2 for i in range(3)]
    assert cut["plane"]["normal"] == [1.0, 0.0, 0.0]
    assert cut["plane"]["origin_mm"] == pytest.approx(middle, abs=1e-9)


def _corners(built: Built, name: str) -> list[tuple[float, float, float]]:
    sheet = compose_sheet("BRK-0001", built, _table("BRK-0001"))
    feature = sheet.features[name]
    assert isinstance(feature, PlaneFeature)
    return list(feature.vertices)


def _pocketed() -> bd.Shape:
    """A 40 x 40 x 10 mm block about the origin with a 12 mm round pocket centred on (7, 3), 7 mm deep: its floor, at
    z = -2, is bounded by one circular edge, whose one vertex is on the rim at (13, 3, -2)."""
    return bd.Box(40, 40, 10) - bd.Pos(7, 3, 3) * bd.Cylinder(6, 10)


FLOOR = {
    "floor": {
        "locator": {"patches": [{"support_type": "plane", "point_mm": [7.0, 3.0, -2.0], "normal": [0, 0, 1]}]}
    }
}


def test_a_normal_axis_through_a_circular_pocket_s_floor_cuts_through_its_centre() -> None:
    """Normal to x through the floor's centre, x = 7: the cut is the block's 40 x 10 mm less the pocket's 12 mm width
    by its 7 mm depth, 316 mm². Through the box round the floor's one vertex it would be x = 13, the rim."""
    part = _pocketed()
    features = resolve.resolve_features(part, FLOOR, {"floor"})
    view = types.SimpleNamespace(
        id="section_a", through=["floor"], normal_axis=types.SimpleNamespace(value="x")
    )
    cut = section.cutting_plane(view, features, {}, [FRONT, TOP])
    assert cut.origin == pytest.approx((7.0, 3.0, -2.0), abs=1e-9)
    assert (cut.normal, cut.parent.id) == ((1.0, 0.0, 0.0), "front")
    drawn = build_section(part, _Record("section_a"), "A", cut, 1.0)
    assert sum(hatch.face_area(face) for face in drawn.faces) == pytest.approx(400.0 - 12.0 * 7.0, abs=1e-3)


def _bored() -> bd.Shape:
    """A 40 x 20 x 10 mm block about the origin with a ⌀6 bore through it along z at x = 5."""
    return bd.Box(40, 20, 10) - bd.Pos(5, 0, 0) * bd.Cylinder(3, 10)


BORE = {
    "bore": {
        "locator": {
            "patches": [{"support_type": "cylinder", "point_mm": [8.0, 0.0, 0.0], "normal": [-1, 0, 0]}]
        }
    }
}
SIDE = ViewPlan("side", (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), "below")


@pytest.mark.parametrize("lean", [0.0, 1e-5], ids=["exact", "leaning"])
def test_a_section_normal_to_z_under_a_plan_principal_keeps_the_plan_s_y_up(lean: float) -> None:
    """In a stated XYZ frame, a principal plan along z (exactly, or leaning 10⁻⁵ rad toward x, which the planner
    still takes as a plan), a side view along +y, and a section normal to z through the bore's centre: the section is
    seen as the plan is, +y up, rather than undefined (exact) or rolled to -x up (leaning)."""
    part = _bored()
    features = resolve.resolve_features(part, BORE, {"bore"})
    plan = ViewPlan(
        "plan",
        (math.sin(lean), 0.0, math.cos(lean)),
        (0.0, 1.0, 0.0),
        (math.cos(lean), 0.0, -math.sin(lean)),
        "principal",
    )
    frame = Frame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    view = types.SimpleNamespace(
        id="section_a", through=["bore"], normal_axis=types.SimpleNamespace(value="z")
    )
    cut = section.cutting_plane(view, features, {}, [plan, SIDE], frame)
    assert (cut.origin, cut.normal, cut.parent.id) == ((5.0, 0.0, 0.0), (0.0, 0.0, 1.0), "side")
    drawn = build_section(part, _Record("section_a"), "A", cut, 1.0)
    assert drawn.view.plan.up == pytest.approx((0.0, 1.0, 0.0), abs=1e-9)
    assert drawn.view.plan.right == pytest.approx((1.0, 0.0, 0.0), abs=1e-9)


def test_a_section_naming_a_selector_it_doesnt_own_is_refused(brk_0001: Built, tmp_path: Path) -> None:
    table = _section_view(_table("BRK-0001"), normal_to="base_top_face")
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        (
            "drawing.unsupported",
            "view section_a: normal_to: a section view's plane comes from its through references",
        )
    ]
    other = _table("BRK-0001")
    other["views"][1]["through"] = ["hole"]
    assert refusal(draw(tmp_path / "other", "BRK-0001", brk_0001, other)) == [
        ("drawing.unsupported", "view top: through: the sheet draws views normal_to a plane only")
    ]


@dataclasses.dataclass
class _Record:
    id: str


def test_a_section_that_cuts_no_material_refuses_the_sheet(sheet: Sheet) -> None:
    """A plane that misses the part is refused with the check's code, before any view is drawn."""
    far = Cut((25.0, 500.0, 0.0), (0.0, -1.0, 0.0), sheet.views["top"].plan, sheet.views["front"].plan)
    with pytest.raises(DrawingRefused) as raised:
        build_section(bd.Box(10, 10, 10), _Record("section_a"), "A", far, 2.0)
    assert [(f.code, f.message) for f in raised.value.findings] == [
        ("section.no_material", "section section_a: the cutting plane cuts no material")
    ]


def test_the_hatch_lattice_of_the_painted_list_is_the_kernels(sheet: Sheet) -> None:
    """The lining over each cut face is its lattice at 45 degrees, cut at the outline: every painted line lies on the
    face and the faces' lattices share one spacing of a third of the typical width."""
    (section,) = sheet.sections
    width = hatch.typical_width(section.faces)
    assert width == pytest.approx(3.7527, abs=1e-3)  # 2 x (24 + 97.42) / (28 + 101.42) mm, at 2:1
    spacing = hatch.spacing_for(width)
    lines = [p for p in sheet.annotations if isinstance(p, Line) and p.role == "hatch"]
    assert all(any(hatch.lies_in(p.segment, face) for face in section.faces) for p in lines)
    levels = sorted({round((p.segment.a.x + p.segment.a.y) / math.sqrt(2), 3) for p in lines})
    assert min(b - a for a, b in zip(levels, levels[1:], strict=False)) == pytest.approx(spacing, abs=2e-3)


def test_cut_faces_past_the_contract_s_bounds_are_over_budget_before_they_reach_the_painted_list() -> None:
    refuse_over_bounds("section_a", [[4]] * 64)  # at the bounds
    for counts in ([[4]] * 65, [[4] * 17], [[2049]], [[2000]] * 11):
        with pytest.raises(DrawingRefused) as raised:
            refuse_over_bounds("section_a", counts)
        assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]


def test_a_tilted_section_draws_its_cut_faces_on_the_view_s_own_projection() -> None:
    """A 20 mm cube cut through its centre with the normal (0, 1, 1)/sqrt 2, at 1:1: the cut is 20 x 20 sqrt 2 mm,
    and its loop on the sheet is the visible outline ``drawing_view`` draws, not a square-on projection of it."""
    normal = (0.0, math.sqrt(0.5), math.sqrt(0.5))
    cut = Cut((0.0, 0.0, 0.0), normal, TOP, FRONT)
    drawn = build_section(bd.Box(20, 20, 20), _Record("section_a"), "A", cut, 1.0)
    ((loop,),) = drawn.faces
    xs, ys = [p.x for p in loop], [p.y for p in loop]
    assert (max(xs) - min(xs), max(ys) - min(ys)) == pytest.approx((20.0, 20 * math.sqrt(2)), abs=1e-3)
    box = drawn.view.box
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((box.x0, box.y0, box.x1, box.y1), abs=1e-3)
    plan = drawn.view.plan
    assert [section.dot(plan.up, plan.up), section.dot(plan.right, plan.right)] == pytest.approx([1.0, 1.0])
    assert [section.dot(plan.up, normal), section.dot(plan.right, normal)] == pytest.approx(
        [0.0, 0.0], abs=1e-12
    )


def _box(low: tuple[float, float, float], high: tuple[float, float, float]) -> bd.Solid:
    size = [h - lo for lo, h in zip(low, high, strict=True)]
    return bd.Pos(*low) * bd.Box(*size, align=(bd.Align.MIN, bd.Align.MIN, bd.Align.MIN))


def test_a_shoulder_that_lay_in_the_plane_before_the_cut_is_not_hatched() -> None:
    """A wide bar [-20, 20] x [-10, 0] with a block [-20, 0] x [0, 10] on half of it, cut at y = 0 and seen from +y:
    the material cut is the block's foot, 200 mm\u00b2; the bar's top at x > 0 was already the part's surface."""
    part = _box((-20, -10, -5), (20, 0, 5)).fuse(_box((-20, 0, -5), (0, 10, 5)))
    cut = Cut((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), TOP, FRONT)
    drawn = build_section(part, _Record("section_a"), "A", cut, 1.0)
    assert sum(hatch.face_area(face) for face in drawn.faces) == pytest.approx(200.0, abs=1e-6)
    sides = sorted(drawn.view.to_sheet(p).x for p in ((0.0, 0.0, 0.0), (-20.0, 0.0, 0.0)))
    points = [p for face in drawn.faces for loop in face for p in loop]
    assert all(sides[0] - 1e-6 <= p.x <= sides[1] + 1e-6 for p in points)
    lining = fill_primitives(drawn)
    assert lining and all(
        sides[0] - 1e-6 <= q.x <= sides[1] + 1e-6
        for p in lining
        if isinstance(p, Line)
        for q in (p.segment.a, p.segment.b)
    ), "no hatch on the shoulder at x > 0"


def test_a_body_that_ends_at_the_plane_beside_one_past_it_cuts_no_material() -> None:
    """Two bodies, one ending at y = 0 and one wholly at y > 0 past a gap: the plane at y = 0 cuts neither."""
    part = bd.Compound(children=[_box((-20, -10, -5), (20, 0, 5)), _box((-20, 5, -5), (20, 15, 5))])
    cut = Cut((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), TOP, FRONT)
    with pytest.raises(DrawingRefused) as raised:
        build_section(part, _Record("section_a"), "A", cut, 1.0)
    assert [(f.code, f.message) for f in raised.value.findings] == [
        ("section.no_material", "section section_a: the cutting plane cuts no material")
    ]


def _spied(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Count the section's calls to ``samples`` and ``draw_view``."""
    calls = {"samples": 0, "draw_view": 0}
    for name in calls:
        original = getattr(section, name)

        def counted(*args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            calls[_name] += 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(section, name, counted)
    return calls


@pytest.mark.parametrize(
    ("part", "message"),
    [
        (
            _box((0, -5, 0), (262, 5, 2)).fuse(
                *(_box((4 * k, -5, 2), (4 * k + 2, 5, 20)) for k in range(66))
            ),
            "section section_a: its cut faces pass 64 faces",
        ),
        (
            _box((0, 0, 0), (200, 20, 4))
            - [bd.Pos(10 + 11 * k, 10, 2) * bd.Cylinder(2, 10) for k in range(17)],
            "section section_a: its cut faces pass 16 loops of a face",
        ),
    ],
    ids=["a-66-tooth-comb", "a-plate-with-17-holes"],
)
def test_cut_faces_past_the_bounds_are_refused_before_any_is_sampled_or_drawn(
    monkeypatch: pytest.MonkeyPatch, part: bd.Shape, message: str
) -> None:
    calls = _spied(monkeypatch)
    cut = Cut((0.0, 0.0, 10.0 if "64" in message else 2.0), (0.0, 0.0, 1.0), FRONT, FRONT)
    with pytest.raises(DrawingRefused) as raised:
        build_section(part, _Record("section_a"), "A", cut, 1.0)
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
    assert raised.value.findings[0].message.startswith(message)
    assert calls == {"samples": 0, "draw_view": 0}


def test_a_section_id_that_repeats_another_view_s_is_refused(brk_0001: Built, tmp_path: Path) -> None:
    """``section_a`` renamed ``top``, beside the orthographic ``top``: the section's view and parent would both name
    ``top``."""
    table = _section_view(_table("BRK-0001"), id="top")
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        (
            "drawing.table_invalid",
            "views: id top names 2 views; each view needs its own id",
        )
    ]


def test_views_whose_svg_passes_what_one_sheet_carries_stop_at_the_view_that_passes_it(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = []
    original = compose_module.draw_view

    def counted(*args: Any, **kwargs: Any) -> Any:
        drawn.append(args[1].id)
        return original(*args, **kwargs)

    monkeypatch.setattr(compose_module, "draw_view", counted)
    monkeypatch.setattr(compose_module, "MAX_SHEET_SVG_BYTES", 1)
    with pytest.raises(DrawingRefused) as raised:
        compose_sheet("BRK-0001", brk_0001, _table("BRK-0001"))
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
    assert drawn == ["front"]


def test_a_sheet_whose_reply_passes_the_reply_bound_is_over_budget(
    brk_0001: Built, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "project").mkdir()
    staged = _staged(brk_0001, tmp_path / "project")
    request = KernelDrawSheetInput.model_validate(
        {
            "operation": "draw_sheet",
            "pn": "BRK-0001",
            "step": _ref(staged.step),
            "features": _ref(staged.features),
            "drawing": _table("BRK-0001"),
            "defaults": DEFAULTS,
            "title_block": TITLE,
        }
    )
    shape, features = bd.import_step(str(brk_0001.step)), serve._features(request, tmp_path)
    ctx = Context(
        Request(1, tmp_path, frozenset(), threading.Event(), framing.DEFAULT_MAX_MESSAGE_BYTES),
        lambda *_: None,
    )
    values, coverage = serve._values(request, shape, features, ctx)
    assert coverage.status.value == "pass"
    size = len(json.dumps(values, separators=(",", ":")).encode())
    monkeypatch.setattr(serve, "MAX_REPLY_BYTES", size - 1)
    values, coverage = serve._values(request, shape, features, ctx)
    assert coverage.status.value == "fail"
    assert [f["code"] for f in values["findings"]] == ["drawing.over_budget"]


def _value(primitives: list[Any], owner: str) -> Text:
    return next(p for p in primitives if isinstance(p, Text) and p.role == "value" and p.owner == owner)


def test_the_placer_keeps_a_dimension_clear_of_a_section_arrowhead_of_the_same_id(sheet: Sheet) -> None:
    """A section's arrowhead over where the placer would put ``height``'s value, owned by a section named
    ``height`` too: the value moves clear of it, as it would of any other annotation's."""
    model, views, features = sheet.model, sheet.views, sheet.features
    free = _value(
        layout.lay_out(model, views, features, layout.place(model, views, features)).primitives, "height"
    )
    middle = Point((free.box.x0 + free.box.x1) / 2, (free.box.y0 + free.box.y1) / 2)
    arrow = Polygon(
        (middle + Point(0.0, -2.5), middle + Point(-1.5, 2.5), middle + Point(1.5, 2.5)),
        True,
        0.25,
        "section",
        "height",
    )
    assert lint.fill_covers(arrow, free.box)
    chosen = layout.place(model, views, features, fixed=[arrow])
    moved = _value(layout.lay_out(model, views, features, chosen).primitives, "height")
    assert not lint.fill_covers(arrow, moved.box)


def _studded(count: int) -> bd.Shape:
    """A 100 x 100 x 2 mm plate with ``count`` 4 x 4 mm studs on its top, none at its edge, so the plate's top is one
    face round every stud's foot."""
    studs = [
        _box((6 + 10 * (k % 9), 6 + 10 * (k // 9), 2), (10 + 10 * (k % 9), 10 + 10 * (k // 9), 6))
        for k in range(count)
    ]
    return _box((0, 0, 0), (100, 100, 2)).fuse(*studs)


def _intersections(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    made = [0]
    original = bd.Face.intersect

    def counted(self: bd.Face, *args: Any) -> Any:
        made[0] += 1
        return original(self, *args)

    monkeypatch.setattr(bd.Face, "intersect", counted)
    return made


def test_the_cut_face_search_intersects_only_faces_whose_boxes_may_share_an_area(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 48 mm bar with 12 blocks on its top and 12 under it, cut at its top: the plate's top between the blocks
    lies in the plane, and no strip of it shares an area with a block's foot, whose boxes only touch it."""
    blocks = [_box((4 * k, 0, 2), (4 * k + 2, 10, 4)) for k in range(12)]
    blocks += [_box((4 * k + 1, 0, -2), (4 * k + 3, 10, 0)) for k in range(12)]
    part = _box((0, 0, 0), (48, 10, 2)).fuse(*blocks)
    made = _intersections(monkeypatch)
    plane = bd.Plane(origin=(0, 0, 2), z_dir=(0, 0, 1))
    _, faces = section.split(part, plane, "section_a", (0.0, 0.0, 1.0))
    assert (len(faces), sum(face.area for face in faces)) == (12, pytest.approx(240.0))
    assert made[0] == 0


@pytest.mark.parametrize(
    ("bound", "message"),
    [
        (
            "MAX_PAIRS",
            "section section_a: the search for its cut faces passes 4 pairs of a kept and a removed face",
        ),
        (
            "MAX_CANDIDATES",
            "section section_a: the search for its cut faces passes 4 faces in the plane",
        ),
    ],
)
def test_a_cut_face_search_past_its_bound_is_refused_where_it_passes_it(
    monkeypatch: pytest.MonkeyPatch, bound: str, message: str
) -> None:
    """A plate with 6 studs cut at its top: the plate's top, one face round the 6 feet, may share an area with each
    foot, and the two sides have 13 faces in the plane. With the bound at 4 the search stops at the 5th, unread.
    ``raising=False`` lets a code without the bound fail on the refusal it doesn't make."""
    part = _studded(6)
    monkeypatch.setattr(section, bound, 4, raising=False)
    made = _intersections(monkeypatch)
    plane = bd.Plane(origin=(0, 0, 2), z_dir=(0, 0, 1))
    with pytest.raises(DrawingRefused) as raised:
        section.split(part, plane, "section_a", (0.0, 0.0, 1.0))
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
    assert raised.value.findings[0].message.startswith(message)
    assert made[0] == (4 if bound == "MAX_PAIRS" else 0)


def test_a_plate_s_studs_cut_at_its_top_are_the_cut_faces() -> None:
    """The same plate within the bounds: its 6 feet, 16 mm\u00b2 each, and not its top round them."""
    plane = bd.Plane(origin=(0, 0, 2), z_dir=(0, 0, 1))
    _, faces = section.split(_studded(6), plane, "section_a", (0.0, 0.0, 1.0))
    assert (len(faces), sum(face.area for face in faces)) == (6, pytest.approx(96.0))


DETAIL_HOLE = {"id": "detail_hole", "kind": "detail", "feature": "hole", "scale": "5:1"}


def _mixed() -> dict[str, Any]:
    """BRK-0001's section table with the 6 mm hole's detail at 5:1 before the section, on A2 to leave room."""
    table = copy.deepcopy(_table("BRK-0001"))
    at = next(index for index, view in enumerate(table["views"]) if view["id"] == "section_a")
    table["views"].insert(at, DETAIL_HOLE)
    table["sheet"]["sizes"] = ["A2"]
    return table


@pytest.fixture(scope="module")
def mixed(brk_0001: Built) -> Sheet:
    return compose_sheet("BRK-0001", brk_0001, _mixed())


def _texts(painted: dict[str, Any], role: str, owner: str) -> list[str]:
    return sorted(
        i["text"]
        for i in painted["items"]
        if i["kind"] == "text" and i["role"] == role and i["owner"] == owner
    )


def test_a_detail_and_a_section_on_one_sheet_take_two_letters_of_one_sequence(
    brk_0001: Built, tmp_path: Path
) -> None:
    """A detail and a section of one sheet are lettered in view order from one sequence, so ``A`` names one view: the
    detail's circle letter and label read ``A``, the section's two plane letters and label ``B``."""
    painted = _painted(draw(tmp_path, "BRK-0001", brk_0001, _mixed()))
    assert painted["page"]["size"] == "A2"
    (detail,), (section,) = painted["details"], painted["sections"]
    assert (detail["view"], detail["letter"], detail["scale"]) == ("detail_hole", "A", "5:1")
    assert (section["view"], section["letter"]) == ("section_a", "B")
    assert _texts(painted, "detail", "detail_hole") == ["A"]
    assert _texts(painted, "label", "detail_hole") == ["A (5:1)"]
    assert _texts(painted, "section", "section_a") == ["B", "B", "B-B"]


def test_the_sheet_s_letters_run_in_view_order_over_details_and_sections_only() -> None:
    """A detail-only and a section-only sheet keep the letters each kind took on its own; a mixed one runs one
    sequence over both kinds, in view order, past the orthographic views."""

    def record(*kinds: str) -> types.SimpleNamespace:
        views = [types.SimpleNamespace(id=f"{kind}_{index}", kind=kind) for index, kind in enumerate(kinds)]
        return types.SimpleNamespace(views=views)

    assert detail.letters(record("orthographic", "detail", "detail")) == {"detail_1": "A", "detail_2": "B"}
    assert detail.letters(record("section", "orthographic", "section")) == {
        "section_0": "A",
        "section_2": "B",
    }
    assert detail.letters(record("detail", "section", "orthographic", "detail")) == {
        "detail_0": "A",
        "section_1": "B",
        "detail_3": "C",
    }


def test_a_detail_and_a_section_that_share_a_letter_refuse_the_sheet(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both views lettered ``A``, painted as their letters say, so only the shared letter is wrong: the detail check
    and the section check each refuse it. ``raising=False`` lets a code without one sequence, which letters both
    ``A`` itself, fail on the findings it doesn't give."""
    shared = {"detail_hole": "A", "section_a": "A"}
    monkeypatch.setattr(detail, "letters", lambda drawing: shared, raising=False)
    monkeypatch.setattr(detail_draw, "letters", lambda drawing: shared, raising=False)
    sheet = compose_sheet("BRK-0001", brk_0001, _mixed())
    assert [(f.code, f.message) for f in checks.check_sheet(sheet)] == [
        (
            "detail.label",
            "letter A: a detail view shares it with another detail or section view of the sheet",
        ),
        (
            "section.plane_marked",
            "letter A: a section view shares it with another section or detail view of the sheet",
        ),
    ]


def _raw(views: Any) -> int:
    return sum(len(view.svg.encode()) for view in views)


def test_the_raw_svg_bound_counts_the_detail_views_with_the_orthographic_and_section_views(
    brk_0001: Built, mixed: Sheet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound on every view's SVG, one byte short of the three kinds together, refuses the sheet, and holds before
    a section is drawn once the details alone pass it."""
    ordinary = [v for v in mixed.views.values() if not isinstance(v, DetailView)]
    details = [v for v in mixed.views.values() if isinstance(v, DetailView)]
    sections = [s.view for s in mixed.sections]
    assert details and sections
    total = _raw(ordinary) + _raw(details) + _raw(sections)
    monkeypatch.setattr(compose_module, "MAX_SHEET_SVG_BYTES", total)
    compose_sheet("BRK-0001", brk_0001, _mixed())
    monkeypatch.setattr(compose_module, "MAX_SHEET_SVG_BYTES", total - 1)
    with pytest.raises(DrawingRefused) as raised:
        compose_sheet("BRK-0001", brk_0001, _mixed())
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
    built = []
    original = compose_module.build_section

    def counted(*args: Any, **kwargs: Any) -> Any:
        built.append(args[1].id)
        return original(*args, **kwargs)

    monkeypatch.setattr(compose_module, "build_section", counted)
    monkeypatch.setattr(compose_module, "MAX_SHEET_SVG_BYTES", _raw(ordinary) + _raw(details) - 1)
    with pytest.raises(DrawingRefused) as raised:
        compose_sheet("BRK-0001", brk_0001, _mixed())
    assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
    assert built == []
