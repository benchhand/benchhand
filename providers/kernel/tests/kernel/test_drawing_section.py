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
import tomllib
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
from benchhand_kernel.drawing import checks, hatch  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Tag, Text, line  # noqa: E402
from benchhand_kernel.drawing.section import Cut, build_section, refuse_over_bounds  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from test_drawing import BRK_0002, SOURCE, Built, _build, compose_sheet, draw, refusal  # noqa: E402

SECTION_PROJECT = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "bracket-sheet-section"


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
    (section,) = sheet.sections
    assert section.view.hidden == ()
    assert section.view.visible
    svg = _view(_painted(drawn), "section_a")["svg"]
    assert "stroke-dasharray" not in svg and 'class="hidden"' not in svg


def test_brk_0002_s_section_equals_brk_0001_s_within_0_005_mm(sheet: Sheet, tmp_path: Path) -> None:
    """The CadQuery bracket's AP242, read by build123d, gives the same section: its edges, its cut faces' loops and
    its lining lie on the other's both ways, relative to each section view's model origin."""
    other = compose_sheet("BRK-0002", BRK_0002, _table("BRK-0002"))
    (a,), (b,) = sheet.sections, other.sections
    assert (b.id, b.letter, b.parent) == (a.id, a.letter, a.parent)
    assert len(a.faces) == len(b.faces) == 2

    def apart(first: list[Segment], second: list[Segment]) -> float:
        return max(
            min(distance_to_segment(p, s) for s in second)
            for first_s in first
            for p in (first_s.a, first_s.b)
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


def test_two_clean_draws_give_the_same_sheet_byte_for_byte(
    brk_0001: Built, drawn: dict[str, Any], tmp_path: Path
) -> None:
    again = draw(tmp_path, "BRK-0001", brk_0001, _table("BRK-0001"))
    assert json.dumps(again["output"], sort_keys=True) == json.dumps(drawn["output"], sort_keys=True)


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
            {"normal_axis": "z"},
            "view section_a: its axis isn't in the plane normal to z",
        ),
    ],
    ids=["a-plane", "normal-axis-along-the-axis"],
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


def test_a_normal_axis_picks_the_plane_a_single_axis_leaves_free(brk_0001: Built, tmp_path: Path) -> None:
    """The plane normal to x through the hole's axis cuts the base across the hole, so its parent is the front view."""
    table = _section_view(_table("BRK-0001"), normal_axis="x")
    painted = _painted(draw(tmp_path, "BRK-0001", brk_0001, table))
    (section,) = painted["sections"]
    assert section["plane"] == {"origin_mm": [25.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]}
    assert section["parent"] == "front"
    assert {round(_angle(item), 2) for item in _items(painted, "hatch")} <= {45.0, 0.0, 90.0}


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
    square = tuple(Point(x, y) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)))
    refuse_over_bounds("section_a", [(square,)] * 64)  # at the bounds
    for faces in ([(square,)] * 65, [(square,) * 17], [(tuple(Point(i, i % 2) for i in range(2049)),)]):
        with pytest.raises(DrawingRefused) as raised:
            refuse_over_bounds("section_a", faces)
        assert [f.code for f in raised.value.findings] == ["drawing.over_budget"]
