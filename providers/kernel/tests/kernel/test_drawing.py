# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Part sheets in the kernel provider (design-v8.7 §10 Part sheets, §14 M4.11; bead bhn-hdcaj.11): ``draw_sheet``
on kernel-build123d, driven over the protocol against the real provider for the sheet it returns, and in process on
the same STEP for the checks, whose negative cases change the painted primitives.

``bracket-sheet`` (``tests/fixtures/bracket-sheet``) is the drawing spike's study L-bracket as a project. BRK-0001 is
built here, through the provider, with its ``features.json``; BRK-0002, the same solid in CadQuery, is the committed
STEP and ``features.json`` of ``fixtures/bracket-sheet-cq``, which ``test_drawing_cadquery.py`` holds to a fresh
CadQuery build.

Ported, as behaviour, from the spike's tests (``research/drawing-layer/tests/``): the extension-line, frame-attachment,
overlap and title-block cases. The rest hold the rule that a sheet is drawn only when it paints every requirement the
table declares exactly: a field the sheet doesn't honour, a stale witness, a frame that doesn't fit its feature, a
leader to geometry the view doesn't draw, and a characteristic dropped from the painted list all refuse it. The
spike's APPROVED-sheet cases aren't ported, because a sheet in a build never reads APPROVED (ADR-0029 as amended,
C-59); its layout-hint cases go with the hints. Each test here starts from one built
part and one drawn sheet, which the module builds once; the provider takes a few seconds, so these run in the kernel
suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import os
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from benchhand_kernel import adapters
from provider_driver import FEATURES, provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip(
        "draw_sheet is kernel-build123d's; test_drawing_cadquery.py holds kernel-cadquery's answer",
        allow_module_level=True,
    )

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks, layout, views  # noqa: E402
from benchhand_kernel.drawing import compose as compose_module  # noqa: E402
from benchhand_kernel.drawing.annotations import Annotations  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.fits import Fit  # noqa: E402
from benchhand_kernel.drawing.geometry import Box, Point, Segment, distance_to_segment  # noqa: E402
from benchhand_kernel.drawing.plan import VISIBLE_MM  # noqa: E402
from benchhand_kernel.drawing.primitives import Circle, FeaturePoint, Line, Polygon, Rect, Tag, Text, line  # noqa: E402
from benchhand_kernel.drawing.resolved import PlaneFeature  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, item  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

PROJECT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet"
CQ = Path(__file__).resolve().parents[1] / "fixtures" / "bracket-sheet-cq"
DATE, REVISION = "2026-12-23", "v0.1.0"
TITLE = {
    "title": "L-bracket 2 mm",
    "material": "PETG",
    "finish": "As printed; deburred",
    "revision": REVISION,
    "date": DATE,
}


def _table(pn: str) -> dict[str, Any]:
    return tomllib.loads((PROJECT / "parts" / pn / "part.toml").read_text(encoding="utf-8"))["drawing"]


DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]


def _ref(path: Path) -> dict[str, str]:
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


@dataclasses.dataclass(frozen=True)
class Built:
    step: Path
    features: Path


def _staged(built: Built, folder: Path) -> Built:
    """``built`` copied into ``folder``, which lies beneath the provider's project root, as the host's inputs do."""
    step, features = (Path(shutil.copy(each, folder / each.name)) for each in (built.step, built.features))
    return Built(step, features)


def _build(base: Path, source: str, **changed: float) -> Built:
    """BRK-0001 built from ``source`` at its part.toml's parameters, with ``changed`` in place of any of them."""
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(base, scratch) as host:
        parameters = tomllib.loads((PROJECT / "parts" / "BRK-0001" / "part.toml").read_text(encoding="utf-8"))
        request = {**part(project, out, "BRK-0001", source), "parameters": parameters["parameters"] | changed}
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("BRK-0001", "pass")]
    folder = out / "parts" / "BRK-0001"
    return Built(folder / "part.step", folder / "features.json")


SOURCE = (PROJECT / "parts" / "BRK-0001" / "model.py").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def brk_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    """BRK-0001 built by kernel-build123d, with its features.json."""
    return _build(tmp_path_factory.mktemp("brk-0001"), SOURCE)


BRK_0002 = Built(CQ / "BRK-0002.step", CQ / "features.json")


def draw(
    tmp_path: Path,
    pn: str,
    built: Built,
    drawing: dict[str, Any] | None = None,
    *,
    features: tuple[str, ...] | None = None,
    **request: Any,
):
    """One draw_sheet request through kernel-build123d, and its result; ``request`` replaces the request's members,
    such as its ``defaults``, and ``features`` the features the host offers in ``initialize``."""
    (tmp_path / "project").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    staged = _staged(built, tmp_path / "project")
    request = {
        "operation": "draw_sheet",
        "pn": pn,
        "step": _ref(staged.step),
        "features": _ref(staged.features),
        "drawing": drawing if drawing is not None else _table(pn),
        "defaults": DEFAULTS,
        "title_block": TITLE,
    } | request
    with provider(tmp_path, tmp_path / "tmp", features or FEATURES) as host:
        return host.inspect(tmp_path / "out", request).result


def refusal(result: dict[str, Any]) -> list[tuple[str, str]]:
    """The findings of a refused sheet, which carries no sheet."""
    assert result["coverage"]["status"] == "fail"
    assert set(result["output"]["values"]) == {"findings"}
    return _findings(result)


def compose_sheet(pn: str, built: Built, drawing: dict[str, Any] | None = None) -> Sheet:
    """The sheet composed in process, before its checks run, from the same STEP and features."""
    entry = json.loads(built.features.read_text(encoding="utf-8"))["parts"][pn]["features"]
    shape = bd.import_step(str(built.step))
    title = Title(pn, TITLE["title"], TITLE["material"], TITLE["finish"], REVISION, DATE)
    record = ProjectPartDrawing.model_validate(drawing if drawing is not None else _table(pn))
    return compose(shape, entry, Asked(record, ProjectProductDrawing.model_validate(DEFAULTS)), title)


@pytest.fixture(scope="module")
def drawn(brk_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(tmp_path_factory.mktemp("drawn"), "BRK-0001", brk_0001)


@pytest.fixture(scope="module")
def sheet(brk_0001: Built) -> Sheet:
    return compose_sheet("BRK-0001", brk_0001)


def _findings(result: dict[str, Any]) -> list[tuple[str, str]]:
    return [(f["code"], f["message"]) for f in result["output"]["values"]["findings"]]


def _texts(painted: list[dict[str, Any]], owner: str) -> list[str]:
    return [
        i["text"] for i in painted if i["kind"] == "text" and i["role"] == "value" and i["owner"] == owner
    ]


# --- the sheet ----------------------------------------------------------------------------------------------------


def test_brk_0001_draws_the_spike_s_sheet_with_no_layout_hints(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass"
    values = drawn["output"]["values"]
    painted, model = values["sheet"], values["annotations"]
    assert [(v["id"], v["beside"]) for v in painted["views"]] == [
        ("front", "principal"),
        ("top", "below"),
        ("right", "left"),
    ]
    assert (painted["scale"], painted["projection"], painted["page"]["size"]) == ("2:1", "first_angle", "A3")
    assert {d["id"]: (d["text"], d["basic"]) for d in model["dimensions"]} == {
        "length": ("40", False),
        "height": ("30", False),
        "base_thickness": ("2", False),
        "upright_thickness": ("2", False),
        "width": ("20", False),
        "hole_diameter": ("\u23006", False),
        "bend_inner_radius": ("R2", False),
        "bend_outer_radius": ("R4", False),
        "hole_location_x": ("25", True),
        "hole_location_y": ("10", True),
    }
    assert [
        (f["id"], f["characteristic"], f["feature"], f["zone"], f["datums"]) for f in model["frames"]
    ] == [
        ("hole_position", "position", "hole", "\u23000.1", ["A", "B", "C"]),
        ("datum_a_flatness", "flatness", "base_bottom_face", "0.05", []),
    ]
    assert [(d["label"], d["feature"]) for d in model["datums"]] == [
        ("A", "base_bottom_face"),
        ("B", "upright_outer_face"),
        ("C", "front_face"),
    ]
    items = painted["items"]
    assert {
        owner: _texts(items, owner) for owner in ("length", "hole_diameter", "hole_position", "texture")
    } == {
        "length": ["40"],
        "hole_diameter": ["\u23006"],
        "hole_position": ["\u23000.1", "A", "B", "C"],
        "texture": ["Ra 3.2"],
    }
    assert {i["owner"] for i in items if i["role"] == "basic"} == {"hole_location_x", "hole_location_y"}
    assert {i["owner"] for i in items if i["kind"] == "rect" and i["role"] == "frame"} == {
        "hole_position",
        "datum_a_flatness",
        "datum_A",
        "datum_B",
        "datum_C",
    }
    assert [i["text"] for i in items if i["role"] == "note"] == [
        "1. Dimensions in mm.",
        "2. Remove burrs; edges per ISO 13715.",
        "3. Edges of undefined shape ISO 13715: external \u22120.3, internal +0.3.",
    ]
    assert model["edges"] == {
        "external": [-0.3, 0.0],
        "internal": [0.0, 0.3],
        "text": "Edges of undefined shape ISO 13715: external \u22120.3, internal +0.3.",
    }


def test_the_position_frame_sits_beneath_the_hole_diameter(drawn: dict[str, Any]) -> None:
    items = drawn["output"]["values"]["sheet"]["items"]
    frame = next(
        i["box"]
        for i in items
        if i["kind"] == "rect" and i["role"] == "frame" and i["owner"] == "hole_position"
    )
    value = next(i["box"] for i in items if i["kind"] == "text" and i["owner"] == "hole_diameter")
    assert (round(frame["y0"] - value["y1"], 4), frame["x0"] == value["x0"]) == (0.5, True)


def test_a4_cant_hold_the_sheet_so_it_is_drawn_on_a3_and_an_a4_only_sheet_is_too_small(
    brk_0001: Built, tmp_path: Path
) -> None:
    table = _table("BRK-0001")
    assert table["sheet"]["sizes"] == ["A4", "A3"]
    table["sheet"]["sizes"] = ["A4"]
    result = draw(tmp_path, "BRK-0001", brk_0001, table)
    assert result["coverage"]["status"] == "fail"
    [(code, message)] = _findings(result)
    assert code == "drawing.sheet_too_small"
    assert message.startswith("no sheet of A4 holds the views and annotations (")


def test_the_sheet_is_drawn_on_the_build123d_0_14_lock(drawn: dict[str, Any]) -> None:
    """C-26: M3.19's lock, build123d 0.14.0, is what draws the sheet."""
    assert drawn["output"]["kernel"] == {"name": "build123d", "version": "0.14.0"}


def test_every_extension_line_has_a_1_mm_gap_and_a_2_mm_overshoot(sheet: Sheet) -> None:
    measured = set()
    for dimension in sheet.dimensions:
        if dimension.dimension_line is None:
            continue
        level = dimension.dimension_line.segment.a
        for fp, extension in zip(dimension.feature_points, dimension.extension_lines, strict=True):
            u = (extension.segment.b - extension.segment.a).unit()
            gap = (
                (extension.segment.a - fp.point).x * u.x
                + (extension.segment.a - fp.point).y * u.y
                - fp.radius
            )
            over = (extension.segment.b - level).x * u.x + (extension.segment.b - level).y * u.y
            assert abs(gap - 1.0) <= 0.1 and abs(over - 2.0) <= 0.1
            measured.add((dimension.id, f"{gap:.3f}", f"{over:.3f}"))
    names = (
        "length",
        "height",
        "base_thickness",
        "upright_thickness",
        "width",
        "hole_location_x",
        "hole_location_y",
    )
    assert measured == {(name, "1.000", "2.000") for name in names}
    assert checks.check_sheet(sheet) == []


def _points(view) -> list[Point]:
    return [p for s in view.visible + view.hidden for p in (s.a, s.b)]


def _apart(first, second) -> float:
    """How far a sampled point of one view's edges lies from the other's, at most."""
    edges = second.visible + second.hidden
    return max(
        min(distance_to_segment(p - first.origin + second.origin, s) for s in edges) for p in _points(first)
    )


def test_brk_0002_s_views_and_dimension_values_equal_brk_0001_s(sheet: Sheet, tmp_path: Path) -> None:
    """The CadQuery bracket's AP242, read by build123d, gives the same sheet within 0.005 mm: each view's edges lie on
    the other's both ways, relative to each view's model origin, and each measured value is the same."""
    other = compose_sheet("BRK-0002", BRK_0002)
    assert list(other.views) == list(sheet.views)
    for name, view in sheet.views.items():
        assert max(_apart(view, other.views[name]), _apart(other.views[name], view)) <= 0.005, name
    assert {d.id: round(d.value, 3) for d in other.model.dimensions} == {
        d.id: round(d.value, 3) for d in sheet.model.dimensions
    }
    assert all(
        abs(a.value - b.value) <= 0.005
        for a, b in zip(sheet.model.dimensions, other.model.dimensions, strict=True)
    )
    assert draw(tmp_path, "BRK-0002", BRK_0002)["coverage"]["status"] == "pass"


def test_the_title_block_reads_draft_not_approved_the_version_and_benchhand(drawn: dict[str, Any]) -> None:
    fields = {f["key"]: f["value"] for f in drawn["output"]["values"]["sheet"]["fields"]}
    items = drawn["output"]["values"]["sheet"]["items"]
    painted = {
        i["owner"]: i["text"]
        for i in items
        if i["kind"] == "text" and i["role"] == "value" and i["owner"] in fields
    }
    expected = {
        "document_status": "DRAFT",
        "approval_person": "NOT APPROVED",
        "revision": REVISION,
        "date_of_issue": DATE,
        "creator": "benchhand",
        "legal_owner": "",
        "identification_number": "BRK-0001",
    }
    assert {key: fields[key] for key in expected} == expected
    assert {key: painted[key] for key in expected} == expected


# --- the checks' negative cases, each made by changing the painted primitives --------------------------------------


def _owned(sheet: Sheet, owner: str, role: str) -> list:
    return [p for p in sheet.annotations if p.role == role and p.owner == owner]


def _with_extension(sheet: Sheet, dimension_id: str, index: int, segment: Segment) -> Sheet:
    """The sheet with the dimension's ``index``-th painted extension line repainted along ``segment``, and its placed
    record left as it was."""
    target = _owned(sheet, dimension_id, "extension")[index]
    return _painted(
        sheet, [dataclasses.replace(p, segment=segment) if p is target else p for p in sheet.annotations]
    )


def _dimension(sheet: Sheet, dimension_id: str):
    return next(d for d in sheet.dimensions if d.id == dimension_id)


def test_a_stub_that_ends_short_of_the_dimension_line_is_refused(sheet: Sheet) -> None:
    start = _owned(sheet, "length", "extension")[1].segment.a
    stub = Segment(start, start + Point(0, -5.0))  # 5 mm long, whatever the dimension line's distance
    findings = checks.check_extension_lines(_with_extension(sheet, "length", 1, stub))
    assert [f.code for f in findings] == ["extension.overshoot"]
    assert findings[0].message.startswith(
        "dimension length: the extension line passes the dimension line by -"
    )


def test_an_extension_line_on_the_part_outline_is_refused(sheet: Sheet) -> None:
    """The 30's lower extension line drawn inward, along the base's bottom edge."""
    height = _dimension(sheet, "height")
    fp = height.feature_points[0].point
    painted = _owned(sheet, "height", "extension")[0].segment
    side = (painted.b - painted.a).unit()
    inward = Segment(fp - side.scaled(1.0), fp - side.scaled(40.0))
    findings = checks.check_extension_lines(_with_extension(sheet, "height", 0, inward))
    assert "extension.on_outline" in {f.code for f in findings}
    assert "dimension height: an extension line lies on the part outline" in {f.message for f in findings}


def test_an_extension_line_that_misses_the_finite_dimension_line_is_refused(sheet: Sheet) -> None:
    """The dimension runs (0,0)-(5,0). The witness from the feature at (10,10), drawn (10,9)-(10,-2), has the 1 mm
    gap and the 2 mm overshoot against the dimension line's supporting line, but never meets the dimension line."""
    view = dataclasses.replace(sheet.views["front"], visible=(Segment(Point(0, 10), Point(10, 10)),))
    length = _dimension(sheet, "length")
    tag = Tag("extension", "witness")
    dimension = dataclasses.replace(
        length,
        id="witness",
        view="front",
        feature_points=(FeaturePoint(Point(0, 10), 0.0), FeaturePoint(Point(10, 10), 0.0)),
    )
    tampered = _painted(
        sheet,
        [
            line(Point(0, 9), Point(0, -2), 0.25, tag),
            line(Point(10, 9), Point(10, -2), 0.25, tag),
            line(Point(0, 0), Point(5, 0), 0.25, Tag("dimension", "witness")),
        ],
    )
    tampered.views = {"front": view}
    tampered.dimensions = [dimension]
    assert [(f.code, f.message) for f in checks.check_extension_lines(tampered)] == [
        ("extension.off_dimension", "dimension witness: an extension line misses the dimension line"),
    ]


def _painted(sheet: Sheet, annotations: list) -> Sheet:
    tampered = copy.copy(sheet)
    tampered.annotations = annotations
    return tampered


def _moved(p, by: Point):
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
    if isinstance(p, (Rect, Text)):
        box = p.box
        return dataclasses.replace(p, box=Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y))
    return p


def test_a_frame_on_its_own_leader_into_the_hole_centre_is_refused(sheet: Sheet) -> None:
    centre = sheet.views["top"].circles[0][0]
    position = next(f for f in sheet.frames if f.id == "hole_position")
    leader = line(Point(position.box.x0, position.box.y1), centre, 0.25, Tag("leader", "hole_position"))
    tampered = _painted(sheet, [*sheet.annotations, leader])
    tampered.frames = [
        dataclasses.replace(f, attached_to=None, leader=leader) if f.id == "hole_position" else f
        for f in sheet.frames
    ]
    assert [(f.code, f.message) for f in checks.check_frame_attachment(tampered)] == [
        (
            "frame.detached",
            "tolerance hole_position: a frame on a feature of size goes with that feature's size dimension",
        ),
    ]


def test_a_frame_painted_away_from_its_size_dimension_is_detached(sheet: Sheet) -> None:
    away = Point(20, -30)
    painted = [_moved(p, away) if p.owner == "hole_position" else p for p in sheet.annotations]
    assert [f.message for f in checks.check_frame_attachment(_painted(sheet, painted))] == [
        "tolerance hole_position: the frame is not directly beneath hole_diameter's value",
        "tolerance hole_position: hole_diameter's leader does not run beneath the frame",
    ]


def test_a_size_dimension_painted_without_its_shoulder_is_detached(sheet: Sheet) -> None:
    size = _dimension(sheet, "hole_diameter")
    assert size.shoulder is not None
    shoulder = next(
        p for p in sheet.annotations if isinstance(p, Line) and p.segment == size.shoulder.segment
    )
    findings = checks.check_frame_attachment(_painted(sheet, [p for p in sheet.annotations if p != shoulder]))
    assert [(f.code, f.message) for f in findings] == [
        ("frame.detached", "tolerance hole_position: hole_diameter's leader does not run beneath the frame"),
    ]


def test_an_outline_whose_stroke_paints_into_a_frame_is_an_overlap(sheet: Sheet) -> None:
    """A 0.50 mm outline whose centreline sits 0.10 mm outside a 0.35 mm frame: the strokes overlap on paper."""
    frame = next(
        p for p in sheet.annotations if isinstance(p, Rect) and p.role == "frame" and p.owner == "datum_C"
    )
    assert (frame.width, VISIBLE_MM) == (0.35, 0.5)
    below = frame.box.y1 + 0.10
    outline = Segment(Point(frame.box.x0, below), Point(frame.box.x1, below))
    tampered = copy.copy(sheet)
    top = sheet.views["top"]
    tampered.views = {**sheet.views, "top": dataclasses.replace(top, visible=(*top.visible, outline))}
    assert [(f.code, f.message) for f in checks.lint_overlaps(tampered)] == [
        ("overlap.geometry", "frame of datum_C lies over the view geometry"),
    ]


def test_a_position_frame_without_its_basic_location_dimensions_is_refused(brk_0001: Built) -> None:
    table = _table("BRK-0001")
    table["dimensions"] = [
        d for d in table["dimensions"] if d["id"] not in {"hole_location_x", "hole_location_y"}
    ]
    with pytest.raises(DrawingRefused) as refused:
        compose_sheet("BRK-0001", brk_0001, table)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        (
            "frame.location_undefined",
            "tolerance hole_position: basic dimensions from its datums do not fully define hole's theoretically "
            "exact location",
        ),
    ]


def _with_painted(sheet: Sheet, key: str, value: str) -> Sheet:
    """The sheet with the title block's painted ``key`` value changed and its side records left as they were."""
    tampered = copy.copy(sheet)
    tampered.furniture = [
        dataclasses.replace(p, text=value)
        if isinstance(p, Text) and p.role == "value" and p.owner == key
        else p
        for p in sheet.furniture
    ]
    return tampered


def test_a_placeholder_field_is_refused(sheet: Sheet) -> None:
    for value in ("TBD", "", "MECHANICAL PROJECT", "REVIEW: material", "n/a"):
        findings = checks.check_title(_with_painted(sheet, "material", value))
        assert [(f.code, f.message) for f in findings] == [
            ("title.placeholder", f"material reads {value!r}, a placeholder")
        ], value


def test_a_field_that_claims_approval_is_unbacked_and_the_required_not_approved_is_not(sheet: Sheet) -> None:
    """C-59: the check refuses a claim of approval, not the word inside the required disclaimer."""
    assert checks.check_title(sheet) == []
    assert [
        (f.code, f.message) for f in checks.check_title(_with_painted(sheet, "document_status", "APPROVED"))
    ] == [
        ("title.unbacked", "document_status reads 'APPROVED'; a sheet in a build reads 'DRAFT'"),
    ]
    assert [
        (f.code, f.message) for f in checks.check_title(_with_painted(sheet, "approval_person", "A. Owner"))
    ] == [
        ("title.unbacked", "approval_person reads 'A. Owner'; a sheet in a build reads 'NOT APPROVED'"),
    ]
    assert [
        (f.code, f.message) for f in checks.check_title(_with_painted(sheet, "title", "L-bracket, approved"))
    ] == [
        ("title.unbacked", "title reads 'L-bracket, approved': a sheet in a build claims no approval"),
    ]
    assert checks.check_title(_with_painted(sheet, "title", "L-bracket, NOT APPROVED")) == []


# --- reconciliation [C-21] ----------------------------------------------------------------------------------------


def test_a_drawing_dimension_deleted_from_the_painted_list_is_missing(sheet: Sheet) -> None:
    painted = _painted(sheet, [p for p in sheet.annotations if p.owner != "length"])
    assert [(f.code, f.message) for f in checks.reconcile(painted)] == [
        ("drawing.characteristic_missing", "dimension length: the sheet paints no value, not its value 40"),
    ]
    assert checks.reconcile(sheet) == []


def test_a_tolerance_dropped_from_the_painted_list_is_missing(sheet: Sheet) -> None:
    painted = _painted(sheet, [p for p in sheet.annotations if p.owner != "hole_position"])
    assert [(f.code, f.message) for f in checks.reconcile(painted)] == [
        (
            "drawing.characteristic_missing",
            "tolerance hole_position: the sheet paints no frame reading \u23000.1 | A | B | C",
        ),
    ]


def test_a_tolerance_moved_to_another_feature_is_missing(sheet: Sheet) -> None:
    """The flatness frame's leader repainted to end on the base's top face, beside its own target."""
    flatness = next(f for f in sheet.frames if f.id == "datum_a_flatness")
    view = sheet.views[flatness.view]
    top_face = sheet.features["base_top_face"]
    assert isinstance(top_face, PlaneFeature)
    ends = sorted((view.to_sheet(v) for v in top_face.vertices), key=lambda p: (p.x, p.y))
    target = (ends[0] + ends[-1]).scaled(0.5)
    moved = [
        dataclasses.replace(p, segment=Segment(p.segment.a, target))
        if isinstance(p, Line) and p.role == "leader" and p.owner == "datum_a_flatness"
        else p
        for p in sheet.annotations
    ]
    assert [(f.code, f.message) for f in checks.reconcile(_painted(sheet, moved))] == [
        (
            "drawing.characteristic_missing",
            "tolerance datum_a_flatness: its painted frame isn't on base_bottom_face",
        ),
    ]


# --- refusals before layout ---------------------------------------------------------------------------------------


def test_an_id_that_features_json_lacks_is_feature_unknown(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    table["dimensions"].append({"id": "slot_width", "operation": "diameter", "features": ["slot"]})
    result = draw(tmp_path, "BRK-0001", brk_0001, table)
    assert result["coverage"]["status"] == "fail"
    assert _findings(result) == [
        ("drawing.feature_unknown", "feature slot: features.json names no such feature of the part")
    ]


def test_a_datum_on_the_flatness_frame_is_refused_before_layout(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    for tolerance in table["geometric_tolerances"]:
        if tolerance["id"] == "datum_a_flatness":
            tolerance["datum_frame"] = ["B"]
    assert _findings(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        (
            "drawing.tolerance_invalid",
            "tolerance datum_a_flatness: flatness is a form tolerance and takes no datum",
        ),
    ]


# --- every declared requirement painted exactly, or the sheet refused ----------------------------------------------


def _with(table: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    """``table`` with ``value`` set at the dotted ``path``; a list step is ``id=<id>``."""
    *steps, last = path.split(".")
    here: Any = table
    for step in steps:
        here = next(each for each in here if each["id"] == step[3:]) if step.startswith("id=") else here[step]
    here[last] = value
    return table


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (
            "features.slot",
            {"presentation": "auto"},
            [("drawing.feature_unknown", "feature slot: features.json names no such feature of the part")],
        ),
        (
            "features.hole",
            {
                "size": "general",
                "thread": {"designation": "M6x1-6H", "standard": "ISO 965-1", "operation": "tap"},
            },
            [("drawing.unsupported", "feature hole: thread: the sheet draws no feature thread yet")],
        ),
        (
            "features.hole",
            {"size": "interface"},
            [
                (
                    "drawing.unsupported",
                    "feature hole: size interface: no fit interface states an ISO 286 class or limits for it, so "
                    "the sheet has no fit to draw",
                )
            ],
        ),
        (
            "features.hole",
            {"edges": {"external": [-0.1, 0.0]}},
            [("drawing.unsupported", "feature hole: edges: the sheet draws no feature edges yet")],
        ),
        (
            "features.base_top_face",
            {"profile": "controlled_model", "profile_tolerance_mm": 0.2},
            [
                (
                    "drawing.unsupported",
                    "feature base_top_face: profile controlled_model: dimension base_thickness names it too; the sheet "
                    "draws a surface the model defines under its profile frame only",
                ),
            ],
        ),
        (
            "features.base_top_face",
            {"profile": "controlled_model"},
            [
                (
                    "drawing.unsupported",
                    "feature base_top_face: profile controlled_model: no profile tolerance controls it, so its shape "
                    "is undefined (ISO 1101); give it a profile_tolerance_mm, or name it in a profile_surface "
                    "tolerance",
                ),
                (
                    "drawing.unsupported",
                    "feature base_top_face: profile controlled_model: dimension base_thickness names it too; the sheet "
                    "draws a surface the model defines under its profile frame only",
                ),
            ],
        ),
        (
            "features.base_top_face",
            {"size": "general", "profile_tolerance_mm": 0.2},
            [
                (
                    "drawing.unsupported",
                    "feature base_top_face: profile_tolerance_mm: the sheet draws a profile tolerance of its own only "
                    'on a surface whose true profile the 3D model defines; give it profile = "controlled_model"',
                ),
            ],
        ),
        (
            "features.base_top_face",
            {"surface_texture": {"parameter": "Ra", "limit_um": 1.6, "process": "any"}},
            [
                (
                    "drawing.unsupported",
                    "feature base_top_face: surface_texture: the sheet draws no feature surface_texture yet",
                )
            ],
        ),
    ],
    ids=[
        "unknown-id",
        "thread",
        "interface",
        "feature-edges",
        "profile",
        "uncontrolled-profile",
        "own-profile-no-model",
        "feature-texture",
    ],
)
def test_draw_sheet_refuses_unfulfilled_feature_intent(
    brk_0001: Built, tmp_path: Path, path: str, value: Any, expected: list[tuple[str, str]]
) -> None:
    table = _with(_table("BRK-0001"), path, value)
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == expected


def test_the_edge_limits_are_painted_as_the_table_states_them(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    table["edges"] = {"external": [-0.5, -0.1], "internal": [-0.05, 0.05]}
    values = draw(tmp_path, "BRK-0001", brk_0001, table)["output"]["values"]
    text = "Edges of undefined shape ISO 13715: external \u22120.1/\u22120.5, internal \u00b10.05."
    assert [i["text"] for i in values["sheet"]["items"] if i["owner"] == "edges"] == [f"3. {text}"]
    assert values["annotations"]["edges"]["text"] == text


def test_edge_limits_are_painted_exactly_as_the_table_states_them(brk_0001: Built, tmp_path: Path) -> None:
    """-0.1234 is painted as it is written: the old three-decimal formatter painted it as -0.123."""
    table = _table("BRK-0001")
    table["edges"] = {"external": [-0.1234, 0.0], "internal": [0.0, 0.3]}
    values = draw(tmp_path, "BRK-0001", brk_0001, table)["output"]["values"]
    text = "Edges of undefined shape ISO 13715: external \u22120.1234, internal +0.3."
    assert [i["text"] for i in values["sheet"]["items"] if i["owner"] == "edges"] == [f"3. {text}"]
    assert values["annotations"]["edges"] == {
        "external": [-0.1234, 0.0],
        "internal": [0.0, 0.3],
        "text": text,
    }


def test_a_general_size_that_no_dimension_gives_is_covered_by_the_model_note(
    brk_0001: Built, tmp_path: Path
) -> None:
    """bend_outer keeps size = "general" with its radius dimension gone: the 3D model defines it, and the sheet draws
    the one general note, as a sheet of no dimension for it (batch H(a))."""
    table = _table("BRK-0001")
    table["dimensions"] = [d for d in table["dimensions"] if d["id"] != "bend_outer_radius"]
    assert table["features"]["bend_outer"] == {"size": "general"}
    result = draw(tmp_path, "BRK-0001", brk_0001, table)
    assert result["coverage"]["status"] == "pass"
    items = result["output"]["values"]["sheet"]["items"]
    texts = [i["text"] for i in items if i["owner"] == "model"]
    assert [t.partition(". ")[2] for t in texts] == [
        "Undimensioned features: per the 3D model, general tolerance applies"
    ]
    assert "bend_outer_radius" not in {i["owner"] for i in items}


def test_edge_limits_whose_lower_is_above_their_upper_are_invalid(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    table["edges"]["internal"] = [0.3, 0.0]
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        ("drawing.tolerance_invalid", "edges internal: the lower limit 0.3 is above the upper 0")
    ]


def _features_with(built: Built, folder: Path, change) -> Built:
    document = json.loads(built.features.read_text(encoding="utf-8"))
    change(document["parts"]["BRK-0001"]["features"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "features.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return Built(built.step, path)


@pytest.mark.parametrize(
    ("patch", "expected"),
    [
        (
            {"support_type": "cylinder", "point_mm": [25.0, 0.0, 30.0], "normal": [-1.0, 0.0, 0.0]},
            "feature hole: patch 1 matches no cylinder face of the part's STEP at its witness point with its normal",
        ),
        (
            {"support_type": "cylinder", "point_mm": [22.0, 0.0, 1.0], "normal": [-1.0, 0.0, 0.0]},
            "feature hole: patch 1 matches no cylinder face of the part's STEP at its witness point with its normal",
        ),
        (
            {"support_type": "plane", "point_mm": [28.0, 0.0, 1.0], "normal": [-1.0, 0.0, 0.0]},
            "feature hole: patch 1 matches no plane face of the part's STEP at its witness point with its normal",
        ),
    ],
    ids=["outside-the-solid", "normal-reversed", "wrong-support"],
)
def test_every_feature_patch_must_resolve_on_the_step(
    brk_0001: Built, tmp_path: Path, patch: dict[str, Any], expected: str
) -> None:
    """BRK-0001's bore witness stays valid; a second witness that doesn't hold on its own refuses the feature."""
    stale = _features_with(
        brk_0001, tmp_path / "features", lambda f: f["hole"]["locator"]["patches"].append(patch)
    )
    assert refusal(draw(tmp_path, "BRK-0001", stale)) == [("drawing.feature_unknown", expected)]


def test_a_witness_normal_is_compared_by_its_direction_not_its_length(
    brk_0001: Built, tmp_path: Path
) -> None:
    """A second bore witness at the first one's point, with a normal 37 degrees off the face's and twice as long:
    its raw dot product with the face's normal is 2, which passed the cosine bound; normalised it is 0.8."""

    def wrong_normal(features: dict[str, Any]) -> None:
        patches = features["hole"]["locator"]["patches"]
        nx, ny, nz = patches[0]["normal"]
        across = (-ny, nx, 0.0) if abs(nz) < 0.9 else (0.0, -nz, ny)  # square to the normal
        scale = 1.5 / (sum(c * c for c in across) ** 0.5)
        normal = [2 * n + scale * a for n, a in zip((nx, ny, nz), across, strict=True)]
        patches.append(dict(patches[0], normal=normal))

    stale = _features_with(brk_0001, tmp_path / "features", wrong_normal)
    assert refusal(draw(tmp_path, "BRK-0001", stale)) == [
        (
            "drawing.feature_unknown",
            "feature hole: patch 1 matches no cylinder face of the part's STEP at its witness point with its normal",
        )
    ]


def test_bend_radius_note_tracks_the_built_step(tmp_path: Path) -> None:
    """BRK-0001 built with a 3 mm bend: the painted radii are the STEP's, the drawing table unchanged."""
    built = _build(tmp_path / "build", SOURCE, bend_radius=3.0)
    result = draw(tmp_path / "draw", "BRK-0001", built)
    assert result["coverage"]["status"] == "pass"
    items = result["output"]["values"]["sheet"]["items"]
    assert {owner: _texts(items, owner) for owner in ("bend_inner_radius", "bend_outer_radius")} == {
        "bend_inner_radius": ["R3"],
        "bend_outer_radius": ["R5"],
    }


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        ("views.id=top.scale", "auto", "view top: scale auto: the sheet draws every view at its own scale"),
        ("views.id=top.scale", "1:1", "view top: scale 1:1: the sheet draws every view at the sheet's scale"),
        ("views.id=top.sheet", 2, "view top: sheet 2: the sheet draws one sheet for a host that doesn't negotiate multi-sheet"),
        ("views.id=top.toward", "front_face", "view top: toward: the sheet draws views normal_to a plane only"),
        (
            "dimensions.id=hole_location_x.instance",
            2,
            "dimension hole_location_x: instance 2: the sheet resolves one centre for an axis feature, instance 1",
        ),
        (
            "dimensions.id=width.presentation",
            "section",
            "dimension width: presentation section: the sheet draws no section view",
        ),
        ("datum_features.A.role", "point", "datum A: role point: the sheet draws plane, axis and clocking datums only"),
        ("sheet.multi_sheet", True, "sheet multi_sheet: the sheet draws one sheet for a host that doesn't negotiate multi-sheet"),
    ],
    ids=["view-scale-auto", "view-scale-other", "view-sheet", "view-toward", "instance", "presentation", "datum-role",
         "multi-sheet"],
)  # fmt: skip
def test_draw_sheet_does_not_ignore_explicit_selectors(
    brk_0001: Built, tmp_path: Path, path: str, value: Any, expected: str
) -> None:
    table = _with(_table("BRK-0001"), path, value)
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [("drawing.unsupported", expected)]


def test_an_axis_datum_on_a_plane_is_refused_before_layout(brk_0001: Built, tmp_path: Path) -> None:
    """M6.4b: a datum of the axis kind names an axis feature; the sheet draws none on a plane, refused by the
    annotation model, before any view is laid out (PR #1497 review r1, P2)."""
    table = _with(_table("BRK-0001"), "datum_features.A.role", "axis")
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        ("drawing.unsupported", "datum A: role axis: base_bottom_face is a plane, not an axis feature")
    ]


def test_a_view_at_the_sheet_s_own_scale_and_instance_1_are_drawn(brk_0001: Built, tmp_path: Path) -> None:
    table = _with(_table("BRK-0001"), "views.id=top.scale", "4:2")
    _with(table, "dimensions.id=hole_location_x.instance", 1)
    assert draw(tmp_path, "BRK-0001", brk_0001, table)["coverage"]["status"] == "pass"


def _painted_lines(result: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The value texts the sheet paints in the title block cell ``key``, top first."""
    items = result["output"]["values"]["sheet"]["items"]
    return [i for i in items if i["kind"] == "text" and i["role"] == "value" and i["owner"] == key]


def _general_tolerance(result: dict[str, Any]) -> tuple[str, str]:
    values = result["output"]["values"]["sheet"]
    fields = {f["key"]: f["value"] for f in values["fields"]}
    return fields["general_tolerances"], " ".join(
        i["text"] for i in _painted_lines(result, "general_tolerances")
    )


def test_the_title_block_names_the_part_s_tolerance_policy_with_its_angular_limit(
    brk_0001: Built, tmp_path: Path
) -> None:
    defaults = copy.deepcopy(DEFAULTS)
    defaults["tolerance_policies"]["fdm_fine"] = {
        "kind": "limits",
        "linear_mm": 0.2,
        "angular_deg": 1.0,
        "applies_to": ["fdm"],
        "reference": "the printer's calibration",
    }
    table = _table("BRK-0001")
    table["tolerance_policy"] = "fdm_fine"
    result = draw(tmp_path / "part", "BRK-0001", brk_0001, table, defaults=defaults)
    assert _general_tolerance(result) == ("\u00b10.2 mm, \u00b11\u00b0", "\u00b10.2 mm, \u00b11\u00b0")
    del table["tolerance_policy"]
    defaults["general_tolerance_policy"] = "fdm_fine"
    del defaults["tolerance_policies"]["fdm_fine"]["angular_deg"]
    result = draw(tmp_path / "general", "BRK-0001", brk_0001, table, defaults=defaults)
    assert _general_tolerance(result) == ("\u00b10.2 mm", "\u00b10.2 mm")


def _limits_policy(linear_mm: float, angular_deg: float) -> dict[str, Any]:
    defaults = copy.deepcopy(DEFAULTS)
    defaults["tolerance_policies"]["fdm_fine"] = {
        "kind": "limits",
        "linear_mm": linear_mm,
        "angular_deg": angular_deg,
        "applies_to": ["fdm"],
        "reference": "the printer's calibration",
    }
    defaults["general_tolerance_policy"] = "fdm_fine"
    return defaults


def test_a_policy_s_angular_limit_is_painted_exactly_shrunk_to_fit_or_the_sheet_is_refused(
    brk_0001: Built, tmp_path: Path
) -> None:
    """0.1234567 degrees is painted as it is written, where the old formatter painted 0.123457, at 3.5 mm; limits
    too long for one line at 3.5 mm are painted smaller (bead bhn-2nqrr); limits too long even wrapped at 1.8 mm
    refuse the sheet by that cell's name."""
    table = _table("BRK-0001")
    del table["tolerance_policy"]
    result = draw(tmp_path / "fits", "BRK-0001", brk_0001, table, defaults=_limits_policy(0.2, 0.1234567))
    assert _general_tolerance(result) == ("\u00b10.2 mm, \u00b10.1234567\u00b0",) * 2
    assert [i["size_mm"] for i in _painted_lines(result, "general_tolerances")] == [3.5]
    result = draw(
        tmp_path / "shrunk", "BRK-0001", brk_0001, table, defaults=_limits_policy(0.01234567, 0.1234567)
    )
    assert _general_tolerance(result) == ("\u00b10.01234567 mm, \u00b10.1234567\u00b0",) * 2
    assert [i["size_mm"] for i in _painted_lines(result, "general_tolerances")] == [2.5]
    result = draw(tmp_path / "long", "BRK-0001", brk_0001, table, defaults=_limits_policy(1e-42, 1e-46))
    assert refusal(result) == [("title.overflow", "general_tolerances does not fit its cell")]


def _words(length: int, word: int) -> str:
    """A text of ``length`` characters, words of ``word`` letters split by single spaces."""
    text = " ".join(["w" * word] * (length // (word + 1) + 1))
    return text[:length].rstrip() + "w" * (length - len(text[:length].rstrip()))


LONGEST = {
    "title": _words(200, 9),
    "material": f"{'m' * 63} {'m' * 63}",
    "finish": _words(200, 9),
    "revision": "10.100.1000-rc.12",
}
"""The longest title block a draw request holds that the cells fit: the title and finish at KernelLabel's 200
characters on two lines, the material on two lines of 63, and a 17-character version on one line, all at 1.8 mm."""


def test_the_longest_values_the_title_block_fits_are_shrunk_and_wrapped_into_their_cells(
    brk_0001: Built, tmp_path: Path
) -> None:
    """Every record value at its cell's fit limit is painted inside its cell, shrunk to 1.8 mm and wrapped at a space
    where one line doesn't hold it, and reads back as the field's value (beads bhn-it4fx, bhn-lobti, bhn-sfyrf,
    bhn-h3q4z, bhn-2nqrr). The general tolerance is at its limit too: 49 characters on each of two lines."""
    table = _table("BRK-0001")
    del table["tolerance_policy"]
    block = {**TITLE, **LONGEST}
    result = draw(
        tmp_path, "BRK-0001", brk_0001, table, title_block=block, defaults=_limits_policy(1e-42, 1e-45)
    )
    values = result["output"]["values"]["sheet"]
    fields = {f["key"]: f["value"] for f in values["fields"]}
    expected = {"title": 2, "material": 2, "finish": 2, "revision": 1, "general_tolerances": 2}
    for key, count in expected.items():
        lines = _painted_lines(result, key)
        assert [i["size_mm"] for i in lines] == [1.8] * count, key
        assert " ".join(i["text"] for i in lines) == fields[key]
        tops = [i["box"]["y0"] for i in lines]
        assert tops == sorted(tops) and len(set(tops)) == count, key  # read top line first (review r1, P2)
    assert fields["revision"] == LONGEST["revision"]
    assert len(_general_tolerance(result)[0]) == 49 + 1 + 49


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("title", "t" * 110),  # one word: 109 characters is one line at 1.8 mm
        ("material", f"{'m' * 63} {'m' * 64}"),
        ("finish", "f" * 101),
        ("revision", "10.100.1000-rc.123"),
    ],
)
def test_a_value_one_past_its_cell_s_fit_limit_refuses_the_sheet_by_that_cell(
    brk_0001: Built, tmp_path: Path, key: str, value: str
) -> None:
    """One character past the fit limit is painted at its field's size and refused as ``title.overflow``: the record
    checks refuse it before any build, and the sheet's own check stays the last guard."""
    result = draw(tmp_path, "BRK-0001", brk_0001, title_block={**TITLE, key: value})
    assert refusal(result) == [("title.overflow", f"{key} does not fit its cell")]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {"diameter_zone": True},
            "tolerance datum_a_flatness: flatness has a zone between two parallel planes, not a cylindrical one",
        ),
        (
            {"features": ["hole"]},
            "tolerance datum_a_flatness: flatness controls a plane surface, and hole is an axis",
        ),
    ],
    ids=["diameter-zone", "on-an-axis"],
)
def test_flatness_requires_a_plane_and_a_non_diametral_zone(
    brk_0001: Built, tmp_path: Path, change: dict[str, Any], expected: str
) -> None:
    table = _table("BRK-0001")
    next(t for t in table["geometric_tolerances"] if t["id"] == "datum_a_flatness").update(change)
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [("drawing.tolerance_invalid", expected)]


def test_a_position_frame_without_a_cylindrical_zone_is_unsupported(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    next(t for t in table["geometric_tolerances"] if t["id"] == "hole_position")["diameter_zone"] = False
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [
        (
            "drawing.unsupported",
            "tolerance hole_position: the sheet draws a position frame on an axis with a cylindrical zone only",
        )
    ]


def test_diameter_without_a_drawn_attachment_is_unplaced(sheet: Sheet) -> None:
    """The top view with its outline only: the hole's circle is resolved but not drawn, so no leader can reach it."""
    top = sheet.views["top"]
    centre, radius = top.circles[0]
    outline = tuple(
        s
        for s in top.visible
        if abs((s.a - centre).length() - radius) > 0.1 or abs((s.b - centre).length() - radius) > 0.1
    )
    assert 0 < len(outline) < len(top.visible)
    view = dataclasses.replace(top, visible=outline, circles=())
    diameter = next(d for d in sheet.model.dimensions if d.id == "hole_diameter")
    model = Annotations((diameter,), (), (), None, ())
    with pytest.raises(DrawingRefused) as refused:
        layout.place(model, {"top": view}, sheet.features)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        (
            "drawing.layout_unplaced",
            "dimension hole_diameter: no placement on its views passes the overlap lint",
        ),
    ]
    assert layout.place(model, {"top": top}, sheet.features)  # the same view with its circle places it


def test_a_leader_on_another_edge_that_touches_the_circle_is_unplaced(sheet: Sheet) -> None:
    """The top view without the hole's circle, but with a short straight edge tangent to it where the first leader
    candidate ends: the leader would touch an edge the view draws, but not the hole's."""
    top = sheet.views["top"]
    centre, radius = top.circles[0]
    outline = tuple(
        s
        for s in top.visible
        if abs((s.a - centre).length() - radius) > 0.1 or abs((s.b - centre).length() - radius) > 0.1
    )
    first = layout.LEADER_ANGLES[0]
    u = Point(math.cos(math.radians(first)), -math.sin(math.radians(first)))
    tip, across = centre + u.scaled(radius), Point(-u.y, u.x)
    tangent = Segment(tip - across.scaled(1.0), tip + across.scaled(1.0))
    view = dataclasses.replace(top, visible=(*outline, tangent), circles=())
    diameter = next(d for d in sheet.model.dimensions if d.id == "hole_diameter")
    model = Annotations((diameter,), (), (), None, ())
    with pytest.raises(DrawingRefused) as refused:
        layout.place(model, {"top": view}, sheet.features)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        (
            "drawing.layout_unplaced",
            "dimension hole_diameter: no placement on its views passes the overlap lint",
        ),
    ]


def _without(sheet: Sheet, keep) -> Sheet:
    return _painted(sheet, [p for p in sheet.annotations if keep(p)])


def _codes(findings) -> list[tuple[str, str]]:
    return [(f.code, f.message) for f in findings]


def test_a_shortened_painted_extension_is_an_overshoot_with_the_records_unchanged(sheet: Sheet) -> None:
    assert checks.check_sheet(sheet) == []
    start = _owned(sheet, "length", "extension")[0].segment.a
    short = _with_extension(sheet, "length", 0, Segment(start, start + Point(0, -3.0)))
    [overshoot] = checks.check_sheet(short)
    assert overshoot.code == "extension.overshoot"


def _deletions(sheet: Sheet) -> dict[str, tuple[Any, str]]:
    """What each case keeps of the painted list, and the finding its deletion gives."""
    return {
        "dimension line": (
            lambda p: not (p.role == "dimension" and p.owner == "length"),
            "dimension length: the sheet paints no dimension line for 40",
        ),
        "basic box": (
            lambda p: not (p.role == "basic" and p.owner == "hole_location_x"),
            "dimension hole_location_x: the sheet paints its basic value 25 without its box",
        ),
        "position symbol": (
            lambda p: not (p.role == "symbol" and p.owner == "hole_position"),
            "tolerance hole_position: its frame doesn't paint the position symbol",
        ),
        "radius arrow": (
            lambda p: not (p.role == "arrow" and p.owner == "bend_outer_radius"),
            "dimension bend_outer_radius: its painted lines don't reach bend_outer",
        ),
        "datum triangle": (
            lambda p: not (p.role == "datum" and p.owner == "datum_B"),
            "datum B: the sheet paints no indicator B on upright_outer_face",
        ),
        "edges": (
            lambda p: p.owner != "edges",
            "edges: the sheet doesn't paint 'Edges of undefined shape ISO 13715: external \u22120.3, internal +0.3.'",
        ),
        "texture stroke": (
            lambda p: not (p.owner == "texture" and isinstance(p, Line) and p.segment == _texture_bar(sheet)),
            "surface_texture: the sheet doesn't paint every stroke of the Ra 3.2 symbol",
        ),
        "centre line": (
            lambda p: p is not _first_centre(sheet),
            "feature hole: the sheet paints no centre line of it in view " + _first_centre_view(sheet),
        ),
        "datum stem": (
            lambda p: not (p.role == "leader" and p.owner == "datum_A"),
            "datum A: its indicator has no stem from its triangle to its frame",
        ),
        "frame compartment": (
            lambda p: not (isinstance(p, Line) and p.role == "frame" and p.owner == "hole_position"),
            "tolerance hole_position: its frame doesn't paint every compartment's strokes",
        ),
        "radius shoulder": (
            lambda p: p is not _shoulder(sheet, "bend_inner_radius"),
            "dimension bend_inner_radius: the sheet paints no shoulder under its value R2",
        ),
    }


@pytest.mark.parametrize(
    "case",
    [
        "dimension line",
        "basic box",
        "position symbol",
        "radius arrow",
        "datum triangle",
        "edges",
        "texture stroke",
        "centre line",
        "datum stem",
        "frame compartment",
        "radius shoulder",
    ],
)
def test_checks_refuse_missing_or_broken_painted_characteristics(sheet: Sheet, case: str) -> None:
    """Each case deletes from the painted list only; the placed records stay as they were."""
    keep, message = _deletions(sheet)[case]
    assert _codes(checks.check_sheet(_without(sheet, keep))) == [("drawing.characteristic_missing", message)]


def _texture_bar(sheet: Sheet) -> Segment:
    """The bar across the texture symbol's short leg, which says material shall be removed."""
    bars = [p.segment for p in sheet.annotations if p.owner == "texture" and isinstance(p, Line)]
    return next(s for s in bars if abs(s.a.y - s.b.y) < 1e-9 and (s.b - s.a).length() < 10.0)


def _first_centre(sheet: Sheet):
    return next(p for p in sheet.annotations if p.role == "centre" and p.owner == "centre_hole")


def _first_centre_view(sheet: Sheet) -> str:
    line = _first_centre(sheet)
    return next(
        view_id
        for view_id, view in sheet.views.items()
        if any(item(line) == item(p) for p in layout.centre_lines(view, sheet.features["hole"]))
    )


def _shoulder(sheet: Sheet, owner: str):
    """The dimension's horizontal leader, which carries its value."""
    return next(
        p
        for p in sheet.annotations
        if isinstance(p, Line)
        and p.role == "leader"
        and p.owner == owner
        and abs(p.segment.a.y - p.segment.b.y) < 1e-9
    )


def test_a_linear_dimension_s_arrow_moved_off_its_extension_line_is_missing(sheet: Sheet) -> None:
    arrow = _owned(sheet, "length", "arrow")[0]
    moved = dataclasses.replace(arrow, points=tuple(q + Point(-2.0, 0.0) for q in arrow.points))
    painted = [moved if p is arrow else p for p in sheet.annotations]
    assert _codes(checks.reconcile(_painted(sheet, painted))) == [
        (
            "drawing.characteristic_missing",
            "dimension length: the sheet paints its arrows off its extension lines for 40",
        ),
    ]


def test_a_symbol_swapped_for_another_characteristic_s_is_missing(sheet: Sheet) -> None:
    position = next(p for p in sheet.annotations if isinstance(p, Rect) and p.owner == "hole_position")
    h = position.box.height
    flat = layout.symbol(
        "flatness",
        Box(position.box.x0, position.box.y0, position.box.x0 + h, position.box.y1),
        "hole_position",
    )
    painted = [p for p in sheet.annotations if not (p.role == "symbol" and p.owner == "hole_position")] + flat
    assert _codes(checks.reconcile(_painted(sheet, painted))) == [
        (
            "drawing.characteristic_missing",
            "tolerance hole_position: its frame doesn't paint the position symbol",
        ),
    ]
    assert isinstance(flat[0], Polygon) and not any(isinstance(p, Circle) for p in flat)


def test_a_title_value_that_differs_from_the_request_is_missing(sheet: Sheet) -> None:
    assert _codes(checks.reconcile(_with_painted(sheet, "general_tolerances", "ISO 2768-f"))) == [
        (
            "drawing.characteristic_missing",
            "title block general_tolerances: the sheet paints 'ISO 2768-f', not 'ISO 2768-m'",
        ),
    ]


# --- the stated refusals, the budgets and the inputs ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda t: t.update(
                coordinate_frame={"origin": {"at": "front_face"}, "z": {"normal_to": "base_top_face"}}
            ),
            (
                "drawing.unsupported",
                "coordinate_frame origin at: the sheet places the origin at an intersection of datums or features only",
            ),
        ),
        (
            lambda t: (t["sheet"].update(scale="auto"), t["views"][0].update(scale="2:1")),
            (
                "drawing.unsupported",
                "view front: scale 2:1: an auto sheet draws every view at the scale it chooses",
            ),
        ),
        (
            lambda t: t["sheet"].update(scale="1000:1"),
            ("drawing.over_budget", "scale 1000:1: the sheet draws scales from 1:100 to 100:1"),
        ),
        (
            lambda t: t["sheet"].update(scale="1:101"),
            ("drawing.over_budget", "scale 1:101: the sheet draws scales from 1:100 to 100:1"),
        ),
        (
            lambda t: t.update(views=[dict(t["views"][0], id=f"v{n}") for n in range(17)]),
            ("drawing.over_budget", "the drawing names 17 views; a sheet holds 16"),
        ),
        (
            lambda t: t.update(
                features={
                    **t.get("features", {}),
                    **{name: {"profile": "controlled_model"} for name in ("skin_a", "skin_b")},
                },
                geometric_tolerances=[
                    {
                        "id": f"profile_{n}",
                        "characteristic": "profile_surface",
                        "features": ["skin_a", "skin_b"],
                        "zone_mm": 0.4,
                    }
                    for n in range(501)
                ],
            ),
            (
                "drawing.over_budget",
                "the drawing's tolerances paint 1002 frames, one on each surface a profile controls; "
                "a sheet holds 1000",
            ),
        ),
    ],
    ids=["coordinate-frame", "view-scale-on-auto", "scale-digits", "scale-small", "views", "profile-frames"],
)
def test_the_stated_refusals_and_bounds_draw_no_sheet(
    brk_0001: Built, tmp_path: Path, change, expected: tuple[str, str]
) -> None:
    table = _table("BRK-0001")
    change(table)
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, table)) == [expected]


def test_the_smallest_listed_sheet_that_holds_the_drawing_is_chosen(brk_0001: Built, tmp_path: Path) -> None:
    table = _table("BRK-0001")
    table["sheet"]["sizes"] = ["A1", "A2", "A3"]
    assert draw(tmp_path, "BRK-0001", brk_0001, table)["output"]["values"]["sheet"]["page"]["size"] == "A3"


def test_two_fresh_replies_for_the_same_files_are_byte_for_byte_equal(
    brk_0001: Built, tmp_path: Path
) -> None:
    first = draw(tmp_path / "first", "BRK-0001", brk_0001)
    second = draw(tmp_path / "second", "BRK-0001", brk_0001)
    assert first["coverage"]["status"] == "pass"
    assert json.dumps(first, ensure_ascii=False).encode() == json.dumps(second, ensure_ascii=False).encode()


def _invalid(result: dict[str, Any]) -> tuple[str, str]:
    assert result["coverage"]["status"] == "fail"
    invalid = result["output"]["invalid"]
    return invalid["code"], invalid["message"]


def test_a_view_s_sampled_points_count_each_edge_s_n_plus_1_points(
    brk_0001: Built, sheet: Sheet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound set to the most segments any view samples: counted as segments, every view fits; counted as the
    points they take, n + 1 for an edge of n segments, the view with the most is over it."""
    bound = max(len(view.visible) + len(view.hidden) for view in sheet.views.values())
    monkeypatch.setattr(views, "MAX_SAMPLES", bound)
    with pytest.raises(DrawingRefused) as refused:
        compose_sheet("BRK-0001", brk_0001)
    [finding] = refused.value.findings
    assert finding.code == "drawing.over_budget"
    assert finding.message.startswith("view ") and finding.message.endswith(f" sampled points, over {bound}")


def test_a_view_s_svg_is_bounded_as_it_is_written(brk_0001: Built, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(views, "MAX_SVG_BYTES", 64)
    monkeypatch.setattr(views, "_segments", _never)
    with pytest.raises(DrawingRefused) as refused:
        compose_sheet("BRK-0001", brk_0001)
    assert _codes(refused.value.findings) == [("drawing.over_budget", "view front: its SVG is over 64 bytes")]


def _never(*_: Any) -> None:
    raise AssertionError("an edge was sampled past the SVG bound")


def test_the_painted_items_are_bounded_before_any_sheet_size_is_tried(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With A4 only, which can't hold the sheet, a bound below the laid-out annotations is what refuses it."""
    monkeypatch.setattr(compose_module, "MAX_ITEMS", 10)
    table = _table("BRK-0001")
    table["sheet"]["sizes"] = ["A4"]
    with pytest.raises(DrawingRefused) as refused:
        compose_sheet("BRK-0001", brk_0001, table)
    [finding] = refused.value.findings
    assert finding.code == "drawing.over_budget"
    assert finding.message.startswith("the sheet paints ") and finding.message.endswith(
        " items; a sheet holds 10"
    )


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda f: f["hole"]["locator"]["patches"][0]["point_mm"].__setitem__(1, False),
            "features.json breaks store/features at /parts/BRK-0001/features/hole/locator/patches/0/point_mm/1: "
            "False is not of type 'number'",
        ),
        (
            lambda f: f["hole"]["locator"]["patches"][0].__setitem__("region", None),
            "features.json breaks store/features at /parts/BRK-0001/features/hole/locator/patches/0/region: "
            "None is not of type 'string'",
        ),
    ],
    ids=["false-as-zero", "null-region"],
)
def test_a_features_file_is_held_to_its_schema_before_any_model_reads_it(
    brk_0001: Built, tmp_path: Path, change, expected: str
) -> None:
    broken = _features_with(brk_0001, tmp_path / "features", change)
    assert _invalid(draw(tmp_path, "BRK-0001", broken)) == ("kernel.input_unreadable", expected)


def test_a_step_that_occt_can_t_read_is_unreadable(brk_0001: Built, tmp_path: Path) -> None:
    step = tmp_path / "part.step"
    step.write_text("ISO-10303-21;\nnot a step file\n", encoding="utf-8")
    code, message = _invalid(draw(tmp_path, "BRK-0001", Built(step, brk_0001.features)))
    assert code == "kernel.input_unreadable"
    assert message.startswith("the part's STEP")


# --- auto scale, the open texture and fit text (design-v8.7 §10; M4.15, bead bhn-hdcaj.15) ------------------------


def _auto(*sizes: str) -> dict[str, Any]:
    table = _table("BRK-0001")
    table["sheet"] = {"sizes": list(sizes), "scale": "auto"}
    return table


def _page(result: dict[str, Any]) -> tuple[str, str, str]:
    """The drawn sheet's size, its scale, and the scale its title block paints."""
    assert result["coverage"]["status"] == "pass"
    sheet = result["output"]["values"]["sheet"]
    field = next(each["value"] for each in sheet["fields"] if each["key"] == "scale")
    return sheet["page"]["size"], sheet["scale"], field


def test_auto_takes_the_largest_iso_5455_scale_its_size_holds(brk_0001: Built, tmp_path: Path) -> None:
    assert _page(draw(tmp_path, "BRK-0001", brk_0001, _auto("A3"))) == ("A3", "2:1", "2:1")


def test_on_a4_alone_auto_takes_the_largest_scale_that_fits_it(brk_0001: Built, tmp_path: Path) -> None:
    """At 2:1 the views don't fit A4, nor do they at 1:1; at 1:2 every annotation is placed and the
    record's notes, too long for the room beside the title block, go above it (bead bhn-rhf4e), so the sheet is
    drawn on A4 rather than refused."""
    stated = _table("BRK-0001")
    stated["sheet"] = {"sizes": ["A4"], "scale": "2:1"}
    assert [code for code, _ in refusal(draw(tmp_path / "stated", "BRK-0001", brk_0001, stated))] == [
        "drawing.sheet_too_small"
    ]
    sheet = compose_sheet("BRK-0001", brk_0001, _auto("A4"))
    assert (sheet.size, sheet.scale) == ("A4", "1:2")
    assert checks.check_sheet(sheet) == []


def test_auto_tries_each_scale_on_every_size_before_a_smaller_scale(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-rhf4e: the largest scale at which the views fit, on the smallest sheet that holds them there, so the
    views fill the sheet: 2:1 on A3 rather than 1:2 on A4."""
    tried: list[tuple[str, str]] = []
    original = compose_module._fitted  # noqa: SLF001 - the attempts are the behaviour under test

    def fitted(part: Any, layout: Any, size: str) -> Any:
        tried.append((size, layout.scale))
        return original(part, layout, size)

    monkeypatch.setattr(compose_module, "_fitted", fitted)
    sheet = compose_sheet("BRK-0001", brk_0001, _auto("A4", "A3"))
    assert (sheet.size, sheet.scale) == ("A3", "2:1")
    assert tried[-1] == ("A3", "2:1") and ("A4", "2:1") in tried
    assert tried.index(("A4", "2:1")) < tried.index(("A3", "2:1"))
    assert not any(scale in {"1:1", "1:2"} for _, scale in tried)


def test_a_sheet_request_removes_each_view_s_hidden_lines_and_casts_each_ray_once_across_its_scales(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-dqwa3: ``draw_sheet`` lays the sheet out at each scale ``auto`` tries, and the hidden-line removal
    of a view and a ray toward the viewer are asked again at each; inside the request each is worked out once and
    shared. This counts the work, which a passing sheet and a timing both hide."""
    from benchhand_kernel.drawing import detail_draw
    from benchhand_kernel.drawing.memo import ShapeMemo

    asked: dict[str, int] = {}
    made: dict[str, list[tuple[int, Any]]] = {}

    class Counting(ShapeMemo):
        def get(self, shape: Any, key: Any, make: Any) -> Any:
            asked[self._name] = asked.get(self._name, 0) + 1  # noqa: SLF001 - the work is the behaviour under test

            def counted() -> Any:
                made.setdefault(self._name, []).append((id(shape), key))  # noqa: SLF001
                return make()

            return super().get(shape, key, counted)

    monkeypatch.setattr(views, "HIDDEN_LINES", Counting("hidden-lines", limit=8))
    monkeypatch.setattr(detail_draw, "RAYS_CLEAR", Counting("rays-clear", limit=8))
    entry = json.loads(brk_0001.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    title = Title("BRK-0001", TITLE["title"], TITLE["material"], TITLE["finish"], REVISION, DATE)
    record = ProjectPartDrawing.model_validate(_auto("A4", "A3"))
    asked_of = Asked(record, ProjectProductDrawing.model_validate(DEFAULTS))

    sheet = compose_module.draw_sheet(bd.import_step(str(brk_0001.step)), entry, asked_of, title)

    assert (sheet.size, sheet.scale) == ("A3", "2:1")
    for name in ("hidden-lines", "rays-clear"):
        assert len(made[name]) == len(set(made[name])), name
        assert asked[name] > len(made[name]), (name, asked[name], len(made[name]))


def test_auto_is_too_small_when_no_scale_it_tries_fits(
    brk_0001: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(compose_module, "AUTO_SCALES", ("5:1", "2:1"))
    with pytest.raises(DrawingRefused) as refused:
        compose_sheet("BRK-0001", brk_0001, _auto("A4"))
    assert _codes(refused.value.findings) == [
        (
            "drawing.sheet_too_small",
            "no sheet of A4 holds the views and annotations at any scale from 5:1 to 2:1",
        )
    ]


OPEN = {"open": "no standard gives an as-printed PETG roughness"}


def test_an_open_texture_draws_the_general_note_in_place_of_a_texture(
    brk_0001: Built, tmp_path: Path
) -> None:
    table = _table("BRK-0001")
    table["surface_texture"] = OPEN
    result = draw(tmp_path, "BRK-0001", brk_0001, table)
    assert result["coverage"]["status"] == "pass"
    values = result["output"]["values"]
    texture = [
        (each["kind"], each["text"]) for each in values["sheet"]["items"] if each["owner"] == "texture"
    ]
    assert texture == [("text", "3. Surface texture: not specified")]
    assert "texture" not in values["annotations"]


def test_a_sheet_that_drops_the_open_texture_note_is_refused(brk_0001: Built) -> None:
    table = _table("BRK-0001")
    table["surface_texture"] = OPEN
    sheet = compose_sheet("BRK-0001", brk_0001, table)
    assert checks.reconcile(sheet) == []
    assert _codes(checks.reconcile(_without(sheet, lambda p: p.owner != "texture"))) == [
        (
            "drawing.characteristic_missing",
            "surface_texture: open: the sheet doesn't paint the general note 'Surface texture: not specified'",
        )
    ]


HOLE_FIT = {"feature": "hole", "interface": "IF-001"}


@pytest.mark.parametrize(
    ("fit", "text"),
    [
        ({"class": "H7"}, "\u23006 H7"),
        ({"class": "H7", "size_mm": 6.0}, "\u23006 H7"),
        ({"size_mm": 6.0, "lower_mm": -0.02, "upper_mm": 0.02}, "\u23006 \u00b10.02"),
        ({"size_mm": 6.0, "lower_mm": 0.0, "upper_mm": 0.1}, "\u23006 +0.1/0"),
        (
            {"size_mm": 6.0, "lower_mm": -0.02, "upper_mm": 0.02, "unconfirmed": True},
            "\u23006 \u00b10.02 unconfirmed",
        ),
    ],
    ids=["class", "class-at-its-nominal", "limits", "one-sided", "unconfirmed"],
)
def test_a_size_on_a_fitted_feature_is_followed_by_its_fit(
    brk_0001: Built, tmp_path: Path, fit: dict[str, Any], text: str
) -> None:
    result = draw(tmp_path, "BRK-0001", brk_0001, fits=[HOLE_FIT | fit])
    assert result["coverage"]["status"] == "pass"
    values = result["output"]["values"]
    assert _texts(values["sheet"]["items"], "hole_diameter") == [text]
    dimensions = {each["id"]: each["text"] for each in values["annotations"]["dimensions"]}
    assert dimensions["hole_diameter"] == text
    assert dimensions["hole_location_x"] == "25"  # a location carries no fit


def test_a_feature_of_interface_size_is_drawn_with_its_fit(brk_0001: Built, tmp_path: Path) -> None:
    table = _with(_table("BRK-0001"), "features.hole", {"size": "interface"})
    result = draw(tmp_path, "BRK-0001", brk_0001, table, fits=[HOLE_FIT | {"class": "H7"}])
    assert result["coverage"]["status"] == "pass"
    assert _texts(result["output"]["values"]["sheet"]["items"], "hole_diameter") == ["\u23006 H7"]


HOST_2_29 = (
    "project-root",
    "progress",
    "cancel",
    "artifacts",
    "rich-unfold",
    "integer-parameters",
    "step-import",
    "reach-engagement",
)
"""The features a 2.29.0 host offers: no ``fit-diameter``."""


@pytest.mark.parametrize("offered", [False, True], ids=["2.29.0-host", "fit-diameter"])
def test_a_fitted_whole_bore_no_dimension_sizes_gets_its_diameter_only_for_a_host_that_negotiated_it(
    brk_0001: Built, tmp_path: Path, offered: bool
) -> None:
    """PR #1527 review r1, P0: BRK-0001's hole is an interface size with unconfirmed limits and no dimension of its
    own, beside the table's other explicit dimensions. A 2.29.0 host neither checks a fit on an added diameter nor
    expects its ``drawing.limit_source``, so for it the provider refuses the sheet, as 2.29.0's did, and never
    returns one it would pass; for a host that offers ``fit-diameter`` it adds ``hole_diameter`` with the fit."""
    table = _with(_table("BRK-0001"), "features.hole", {"size": "interface"})
    table["dimensions"] = [d for d in table["dimensions"] if d["id"] != "hole_diameter"]
    assert table["dimensions"]
    fit = HOLE_FIT | {"size_mm": 6.0, "lower_mm": -0.02, "upper_mm": 0.02, "unconfirmed": True}
    features = (*HOST_2_29, "fit-diameter") if offered else HOST_2_29

    result = draw(tmp_path, "BRK-0001", brk_0001, table, features=features, fits=[fit])

    if not offered:
        assert refusal(result) == [
            (
                "drawing.unsupported",
                "feature hole: size interface: no [drawing] dimension gives its size, and the host doesn't offer "
                "fit-diameter, so the sheet adds no diameter to carry its fit; give it a diameter dimension",
            )
        ]
        return
    assert result["coverage"]["status"] == "pass"
    values = result["output"]["values"]
    assert _texts(values["sheet"]["items"], "hole_diameter") == ["\u23006 \u00b10.02 unconfirmed"]
    (added,) = [each for each in values["annotations"]["dimensions"] if each["id"] == "hole_diameter"]
    assert (added["operation"], added["features"]) == ("diameter", ["hole"])


@pytest.mark.parametrize(
    ("fits", "expected"),
    [
        (
            [HOLE_FIT | {"size_mm": 6.1, "lower_mm": -0.02, "upper_mm": 0.02}],
            (
                "drawing.fit_mismatch",
                "dimension hole_diameter: the fit IF-001 states the size 6.1 mm, and the part's STEP measures "
                "6.000 mm, drawn as 6",
            ),
        ),
        (
            [HOLE_FIT | {"size_mm": 6.0004, "lower_mm": -0.0001, "upper_mm": 0.0001}],
            (
                "drawing.fit_mismatch",
                "dimension hole_diameter: the fit IF-001 states the size 6.0004 mm, and the part's STEP measures "
                "6.000 mm, drawn as 6",
            ),
        ),
        (
            [HOLE_FIT | {"class": "H7", "size_mm": 8.0}],
            (
                "drawing.fit_mismatch",
                "dimension hole_diameter: the fit IF-001 states the size 8 mm, and the part's STEP measures "
                "6.000 mm, drawn as 6",
            ),
        ),
        (
            [HOLE_FIT | {"size_mm": 6.0, "lower_mm": 0.1, "upper_mm": -0.1}],
            (
                "drawing.tolerance_invalid",
                "fit IF-001 on hole: the lower deviation +0.1 is above the upper \u22120.1",
            ),
        ),
        (
            [HOLE_FIT | {"class": "H7"}, {"feature": "hole", "interface": "IF-002", "class": "H8"}],
            (
                "drawing.table_invalid",
                "dimension hole_diameter: the fits IF-001, IF-002 state other texts for it: H7, H8",
            ),
        ),
        (
            [{"feature": "bend_inner", "interface": "IF-001", "class": "H7"}],
            ("drawing.unsupported", "dimension bend_inner_radius: a fit follows a diameter, not a radius"),
        ),
    ],
    ids=[
        "size-mismatch",
        "nominal-off-by-less-than-a-drawn-digit",
        "class-off-its-nominal",
        "lower-above-upper",
        "two-texts",
        "radius",
    ],
)
def test_a_fit_the_sheet_can_t_draw_as_stated_refuses_it(
    brk_0001: Built, tmp_path: Path, fits: list[dict[str, Any]], expected: tuple[str, str]
) -> None:
    assert refusal(draw(tmp_path, "BRK-0001", brk_0001, fits=fits)) == [expected]


@pytest.mark.parametrize(
    "fit",
    [
        {"class": "H99"},
        {"class": "G7"},
        {"class": "x6"},
        {"class": "H7", "lower_mm": 0.0, "upper_mm": 0.1, "unconfirmed": True},
        {"class": "H7", "unconfirmed": True},
    ],
    ids=["grade-99", "hole-g", "shaft-x", "class-with-limits", "class-unconfirmed"],
)
def test_a_fit_past_its_contract_is_refused_before_any_sheet_is_drawn(
    brk_0001: Built, tmp_path: Path, fit: dict[str, Any]
) -> None:
    (tmp_path / "project").mkdir()
    (tmp_path / "tmp").mkdir()
    request = {
        "operation": "draw_sheet",
        "pn": "BRK-0001",
        "step": _ref(brk_0001.step),
        "features": _ref(brk_0001.features),
        "drawing": _table("BRK-0001"),
        "defaults": DEFAULTS,
        "title_block": TITLE,
        "fits": [HOLE_FIT | fit],
    }
    with provider(tmp_path, tmp_path / "tmp") as host:
        reply = host.inspect(tmp_path / "out", request).reply
    assert "result" not in reply
    error = reply["error"]["data"]
    assert error["code"] == "invalid-params"
    assert error["detail"]["pointer"] in ("/input/fits/0", "/input/fits/0/class")
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


def test_a_sheet_that_drops_a_fit_from_its_painted_value_is_refused(brk_0001: Built) -> None:
    entry = json.loads(brk_0001.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    record = ProjectPartDrawing.model_validate(_table("BRK-0001"))
    asked = Asked(record, ProjectProductDrawing.model_validate(DEFAULTS), (Fit("hole", "IF-001", "H7"),))
    title = Title("BRK-0001", TITLE["title"], TITLE["material"], TITLE["finish"], REVISION, DATE)
    sheet = compose(bd.import_step(str(brk_0001.step)), entry, asked, title)
    assert checks.reconcile(sheet) == []
    dropped = _painted(
        sheet,
        [
            dataclasses.replace(p, text="\u23006")
            if isinstance(p, Text) and p.owner == "hole_diameter" and p.role == "value"
            else p
            for p in sheet.annotations
        ],
    )
    assert _codes(checks.reconcile(dropped)) == [
        (
            "drawing.characteristic_missing",
            "dimension hole_diameter: the sheet paints ['\u23006'], not its value \u23006 H7",
        )
    ]
