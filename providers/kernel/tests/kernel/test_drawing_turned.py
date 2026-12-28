# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An axis datum on a turned part's sheet (M6.4b, bead bhn-bn3w.9.12).

``turned-spindle`` (``tests/fixtures/turned-spindle``) is a hollow spindle with domed ends: every face of SPN-0001 is
a cylinder, a sphere or a cone, so no plane can be a datum. Its table makes the small bore's axis datum A, with
``role = "axis"``, and holds the large bore to a circular runout of 0.05 about A. The sheet comes through
``draw_sheet`` on the real provider; the reconciliation's negative cases change its painted primitives in process. The
provider takes a few seconds, so these run in the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from provider_driver import provider
from repo_support import CHECKOUT
from test_drawing import SUITE, Built, draw

if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import json  # noqa: E402

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.primitives import Polygon  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

PROJECT = CHECKOUT / "tests" / "fixtures" / "turned-spindle"
PN = "SPN-0001"
DEFAULTS = tomllib.loads((PROJECT / "benchhand.toml").read_text(encoding="utf-8"))["drawing"]
PART = tomllib.loads((PROJECT / "parts" / PN / "part.toml").read_text(encoding="utf-8"))
TABLE = PART["drawing"]
TITLE_BLOCK = {
    "title": "Spindle, hollow",
    "material": "EN AW-6082",
    "finish": "As turned",
    "revision": "v0.1.0",
    "date": "2026-12-28",
}


@pytest.fixture(scope="module")
def spn_0001(tmp_path_factory: pytest.TempPathFactory) -> Built:
    base = tmp_path_factory.mktemp("spindle")
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (PROJECT / "parts" / PN / "model.py").read_text(encoding="utf-8")
    with provider(project, scratch) as host:
        request = {**part(project, out, PN, source), "parameters": PART["parameters"]}
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [(PN, "pass")]
    folder = out / "parts" / PN
    return Built(folder / "part.step", folder / "features.json")


@pytest.fixture(scope="module")
def drawn(spn_0001: Built, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return draw(
        tmp_path_factory.mktemp("drawn"), PN, spn_0001, TABLE, defaults=DEFAULTS, title_block=TITLE_BLOCK
    )


@pytest.fixture(scope="module")
def sheet(spn_0001: Built) -> Sheet:
    entry = json.loads(spn_0001.features.read_text(encoding="utf-8"))["parts"][PN]["features"]
    record, defaults = (
        ProjectPartDrawing.model_validate(TABLE),
        ProjectProductDrawing.model_validate(DEFAULTS),
    )
    title = Title(
        PN, TITLE_BLOCK["title"], TITLE_BLOCK["material"], TITLE_BLOCK["finish"], "v0.1.0", "2026-12-28"
    )
    return compose(bd.import_step(str(spn_0001.step)), entry, Asked(record, defaults), title)


def _items(result: dict[str, Any], owner: str) -> list[dict[str, Any]]:
    return [i for i in result["output"]["values"]["sheet"]["items"] if i["owner"] == owner]


def _texts(result: dict[str, Any], owner: str) -> list[str]:
    return [i["text"] for i in _items(result, owner) if i["kind"] == "text" and i["role"] == "value"]


def test_the_spindle_has_no_planar_face(spn_0001: Built) -> None:
    kinds = {face.geom_type for face in bd.import_step(str(spn_0001.step)).faces()}
    assert kinds == {bd.GeomType.CYLINDER, bd.GeomType.SPHERE, bd.GeomType.CONE}


def test_the_sheet_has_datum_a_on_the_small_bores_axis(drawn: dict[str, Any]) -> None:
    assert drawn["coverage"]["status"] == "pass", drawn["output"]["values"].get("findings")
    values = drawn["output"]["values"]
    assert values["annotations"]["datums"] == [{"label": "A", "feature": "small_bore"}]
    assert _texts(drawn, "datum_A") == ["A"]
    triangle = [i for i in _items(drawn, "datum_A") if i["kind"] == "polygon" and i["role"] == "datum"]
    assert len(triangle) == 1 and triangle[0]["filled"]
    shoulder = [
        i for i in _items(drawn, "small_bore_diameter") if i["kind"] == "line" and i["role"] == "leader"
    ]
    base = triangle[0]["points"][:2]
    assert any(
        abs(s["a"][1] - s["b"][1]) < 1e-9
        and all(abs(p[1] - s["a"][1]) < 1e-9 for p in base)
        and all(min(s["a"][0], s["b"][0]) <= p[0] <= max(s["a"][0], s["b"][0]) for p in base)
        and triangle[0]["points"][2][1] > s["a"][1]
        for s in shoulder
    ), "the triangle's base stands on the small bore's diameter shoulder, its apex below"
    assert _texts(drawn, "small_bore_diameter") == ["\u23006"]


def test_a_runout_frame_refers_to_datum_a(drawn: dict[str, Any]) -> None:
    frames = drawn["output"]["values"]["annotations"]["frames"]
    assert frames == [
        {
            "id": "large_bore_runout",
            "characteristic": "circular_runout",
            "feature": "large_bore",
            "zone_mm": 0.05,
            "zone": "0.05",
            "datums": ["A"],
        }
    ]
    assert sorted(_texts(drawn, "large_bore_runout")) == ["0.05", "A"]
    assert _texts(drawn, "large_bore_diameter") == ["\u230010"]


def test_the_adr_0029_checks_pass_on_the_painted_list(sheet: Sheet) -> None:
    assert checks.check_sheet(sheet) == []


def test_a_datum_triangle_off_the_diameters_shoulder_is_characteristic_missing(sheet: Sheet) -> None:
    moved = [
        dataclasses.replace(p, points=tuple(dataclasses.replace(q, y=q.y + 1.0) for q in p.points))
        if isinstance(p, Polygon) and p.owner == "datum_A" and p.role == "datum"
        else p
        for p in sheet.annotations
    ]
    assert [(f.code, f.message) for f in checks.reconcile(dataclasses.replace(sheet, annotations=moved))] == [
        ("drawing.characteristic_missing", "datum A: the sheet paints no indicator A on small_bore")
    ]


def test_the_runout_symbol_left_out_is_characteristic_missing(sheet: Sheet) -> None:
    kept = [p for p in sheet.annotations if not (p.owner == "large_bore_runout" and p.role == "symbol")]
    assert [(f.code, f.message) for f in checks.reconcile(dataclasses.replace(sheet, annotations=kept))] == [
        (
            "drawing.characteristic_missing",
            "tolerance large_bore_runout: its frame doesn't paint the circular_runout symbol",
        )
    ]


def test_a_spindle_sheet_is_byte_identical_across_two_runs(
    spn_0001: Built, drawn: dict[str, Any], tmp_path: Path
) -> None:
    again = draw(tmp_path, PN, spn_0001, TABLE, defaults=DEFAULTS, title_block=TITLE_BLOCK)
    assert [drawn["coverage"]["status"], again["coverage"]["status"]] == ["pass", "pass"]
    assert json.dumps(again["output"], sort_keys=True) == json.dumps(drawn["output"], sort_keys=True)
