# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``step_query`` lists a STEP file's faces and writes the part.toml ``[features]`` table for the faces its caller
chose (bead bhn-dyj9j; protocol 2.33.0; design note bhn-7m48k section 1). Driven over the protocol against the real
provider and the real kernel, on a tube this suite writes with the provider's own writer;
`task kernel-test -- cadquery|build123d` runs it. The lead's regression: a face cited from the listing, in a table the
kernel wrote or in one a caller wrote from a listed witness, passes a build's validation of the part's STEP; and a STEP
the build refuses as an imported part gets no witness and no table."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import adapters, step
from benchhand_provider import framing
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

PN = "IMP-0003"
TUBE_FACES = 4
LEAST_MESSAGE_BYTES = 65536
"""The least ``maxMessageBytes`` a host may negotiate (``Limits`` in ``contracts/provider/protocol/core.tsp``)."""
MOST_PAGE = 500


def _tube(chamfer: bool = False) -> Any:
    """A tube about z from z 0 to 10: its bore of radius 5 and its outside of radius 10, and with ``chamfer`` a cone
    that widens the bore from radius 5 to radius 6 over its top millimetre."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut  # noqa: PLC0415 - the kernel's OCCT, imported in its suite
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder  # noqa: PLC0415
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt  # noqa: PLC0415

    def axis(z: float) -> Any:
        return gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1))

    tube = BRepAlgoAPI_Cut(
        BRepPrimAPI_MakeCylinder(axis(0.0), 10.0, 10.0).Shape(),
        BRepPrimAPI_MakeCylinder(axis(-1.0), 5.0, 12.0).Shape(),
    ).Shape()
    if not chamfer:
        return tube
    return BRepAlgoAPI_Cut(tube, BRepPrimAPI_MakeCone(axis(9.0), 5.0, 6.0, 1.0).Shape()).Shape()


class Study:
    """A tube written as a STEP file below a project, which a test queries and builds."""

    def __init__(self, base: Path, shape: Any, write: Callable[[Any, Path], None] | None = None) -> None:
        self.base = base
        self.project, self.scratch = base / "project", base / "tmp"
        for folder in (self.project / "parts" / PN, self.scratch):
            folder.mkdir(parents=True)
        self.path = self.project / "parts" / PN / "part.step"
        if write is None:
            step.write_step(shape, "Vendor tube", self.path)
        else:
            write(shape, self.path)
        self.sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.runs = 0
        self._rows: list[dict[str, Any]] | None = None
        self._stack = contextlib.ExitStack()
        self._host: Any = None

    @property
    def host(self) -> Any:
        """One provider for all of this study's requests, started on the first."""
        if self._host is None:
            self._host = self._stack.enter_context(provider(self.project, self.scratch))
        return self._host

    def close(self) -> None:
        self._stack.close()

    def query(self, select: dict[str, Any]) -> Result:
        self.runs += 1
        request = {
            "operation": "step_query",
            "step": {"path": str(self.path), "sha256": self.sha},
            "select": select,
        }
        return self.host.inspect(self.project / f"out-{self.runs}", request)

    def values(self, select: dict[str, Any]) -> dict[str, Any]:
        output = self.query(select).result["output"]
        assert output["operation"] == "step_query", output
        assert "invalid" not in output, output
        return output["values"]

    def refused(self, select: dict[str, Any]) -> dict[str, str]:
        result = self.query(select)
        output = result.result["output"]
        assert set(output) == {"operation", "kernel", "invalid"}, "one finding, no value"
        assert result.result["coverage"]["status"] == "fail"
        return output["invalid"]

    def rows(self) -> list[dict[str, Any]]:
        """Every listed face, asked once: the file doesn't change."""
        if self._rows is None:
            found: list[dict[str, Any]] = self.values({"kind": "face_list"})["face_list"]
            self._rows = found
        return self._rows

    def face(self, kind: str, radius: float | None = None, normal_z: float | None = None) -> int:
        """The index of the one listed face of type ``kind``, with ``radius`` and a witness normal of ``normal_z``
        along z where given."""
        found = [
            row["face"]
            for row in self.rows()
            if row["type"] == kind
            and (radius is None or row["radius_mm"] == pytest.approx(radius))
            and (normal_z is None or row["witness"]["normal"][2] == pytest.approx(normal_z))
        ]
        assert len(found) == 1, (kind, radius, normal_z, found)
        return found[0]

    def build(self, table: dict[str, Any]) -> dict[str, Any]:
        """The part built from this STEP file with ``table`` as its ``[features]`` table, as the build validates it."""
        out = self.base / "out"
        folder = out / "parts" / PN
        folder.mkdir(parents=True, exist_ok=True)
        request = {
            "pn": PN,
            "model": str(self.path),
            "modelFormat": "step",
            "kernel": SUITE,
            "outputs": {
                "step": str(folder / "part.step"),
                "glb": str(folder / "part.glb"),
                "record": str(folder / "build.json"),
                "features": str(folder / "features.json"),
            },
            "expectedSolids": 1,
            "sources": {"root": str(self.project), "files": {f"parts/{PN}/part.step": self.sha}},
            "recordFeatures": table,
        }
        ((row,),) = (self.host.build(out, [request], 1).parts,)
        return row


@pytest.fixture
def studies(tmp_path: Path) -> Iterator[Callable[..., Study]]:
    """Makes the study of a shape below ``tmp_path``, and stops its provider when the test ends."""
    made: list[Study] = []

    def make(shape: Any, write: Callable[[Any, Path], None] | None = None) -> Study:
        made.append(Study(tmp_path, shape, write))
        return made[-1]

    yield make
    for each in made:
        each.close()


@pytest.fixture
def tube(studies: Callable[..., Study]) -> Study:
    return studies(_tube())


def _written(tube: Study, features: dict[str, Any]) -> dict[str, Any]:
    """The ``[features]`` table the kernel writes for ``features``, parsed as a part.toml parses it."""
    values = tube.values({"kind": "features", "features": features})
    assert set(values) == {"toml"}
    return tomllib.loads(values["toml"])["features"]


def test_the_listing_gives_each_face_its_type_axis_radius_witness_and_outward_normal(tube: Study) -> None:
    values = tube.values({"kind": "face_list"})
    assert (values["total_faces"], values["first"]) == (TUBE_FACES, 0)
    rows = values["face_list"]
    assert [row["face"] for row in rows] == [0, 1, 2, 3]
    assert sorted((row["type"], row.get("radius_mm")) for row in rows) == [
        ("cylinder", pytest.approx(5.0)),
        ("cylinder", pytest.approx(10.0)),
        ("plane", None),
        ("plane", None),
    ]
    for row in rows:
        point, normal = row["witness"]["point_mm"], row["witness"]["normal"]
        assert math.hypot(*normal) == pytest.approx(1.0, abs=1e-12)
        if row["type"] == "plane":
            assert ("axis" not in row) and ("radius_mm" not in row)
            assert (round(point[2], 9), round(normal[2], 9)) in {(10.0, 1.0), (0.0, -1.0)}
            continue
        assert abs(row["axis"]["direction"][2]) == pytest.approx(1.0)
        assert row["axis"]["point_mm"][:2] == pytest.approx([0.0, 0.0], abs=1e-9)
        assert math.hypot(point[0], point[1]) == pytest.approx(row["radius_mm"], abs=1e-9)
        outward = (normal[0] * point[0] + normal[1] * point[1]) / row["radius_mm"]
        assert round(outward, 9) == (1.0 if round(row["radius_mm"], 9) == 10.0 else -1.0)


def test_the_listing_is_read_in_pages_with_the_files_face_count(tube: Study) -> None:
    whole = tube.rows()
    assert tube.values({"kind": "face_list"})["face_list"] == whole, (
        "a second load of the same bytes lists the same"
    )
    pages = [tube.values({"kind": "face_list", "first": first, "limit": 2}) for first in (0, 2)]
    assert [(page["total_faces"], page["first"]) for page in pages] == [(TUBE_FACES, 0), (TUBE_FACES, 2)]
    assert [row for page in pages for row in page["face_list"]] == whole
    past = tube.values({"kind": "face_list", "first": 4, "limit": 10})
    assert (past["total_faces"], past["face_list"]) == (TUBE_FACES, [])


def test_a_listed_witness_cited_in_a_table_validates_in_the_build(tube: Study) -> None:
    """The lead's regression: the witness of a listed face, cited by hand in a table, is accepted by the build."""
    bore = next(row for row in tube.rows() if row["type"] == "cylinder" and round(row["radius_mm"], 9) == 5.0)
    table = {
        "bore": {
            "kind": "bore",
            "patches": [
                {
                    "support_type": bore["type"],
                    "point_mm": bore["witness"]["point_mm"],
                    "normal": bore["witness"]["normal"],
                }
            ],
        }
    }
    assert tube.build(table)["status"] == "pass"


def test_the_table_the_kernel_writes_for_chosen_faces_validates_in_the_build(tube: Study) -> None:
    bore, outside, top = (
        tube.face("cylinder", 5.0),
        tube.face("cylinder", 10.0),
        tube.face("plane", normal_z=1.0),
    )
    table = _written(
        tube,
        {
            "bore": {"kind": "bore", "faces": [bore]},
            "outer_diameter": {"kind": "shaft", "faces": [outside, top]},
            "top_face": {"kind": "plane_face", "faces": [top]},
        },
    )
    assert list(table) == ["bore", "outer_diameter", "top_face"]
    assert [(name, feature["kind"], len(feature["patches"])) for name, feature in table.items()] == [
        ("bore", "bore", 1),
        ("outer_diameter", "shaft", 2),
        ("top_face", "plane_face", 1),
    ]
    assert [patch["support_type"] for patch in table["outer_diameter"]["patches"]] == ["cylinder", "plane"]
    assert all("region" not in patch for feature in table.values() for patch in feature["patches"])
    assert tube.build(table)["status"] == "pass"


def test_the_witness_a_table_cites_is_the_one_the_listing_gives(tube: Study) -> None:
    top = next(row for row in tube.rows() if row["type"] == "plane" and row["witness"]["normal"][2] > 0)
    table = _written(tube, {"top_face": {"kind": "plane_face", "faces": [top["face"]]}})
    assert table["top_face"]["patches"] == [
        {"support_type": "plane", "point_mm": top["witness"]["point_mm"], "normal": top["witness"]["normal"]}
    ]


def test_a_bores_lead_in_cone_is_written_with_its_region_and_validates(
    studies: Callable[..., Study],
) -> None:
    chamfered = studies(_tube(chamfer=True))
    bore, cone = chamfered.face("cylinder", 5.0), chamfered.face("cone")
    table = _written(chamfered, {"bore": {"kind": "bore", "faces": [bore, cone], "lead_in": [cone]}})
    assert [(patch["support_type"], patch.get("region")) for patch in table["bore"]["patches"]] == [
        ("cylinder", None),
        ("cone", "lead_in"),
    ]
    assert chamfered.build(table)["status"] == "pass"


def test_the_listing_gives_a_cone_its_axis_and_a_radius(studies: Callable[..., Study]) -> None:
    chamfered = studies(_tube(chamfer=True))
    (cone,) = [row for row in chamfered.rows() if row["type"] == "cone"]
    assert abs(cone["axis"]["direction"][2]) == pytest.approx(1.0)
    assert cone["radius_mm"] > 0.0
    assert 9.0 <= cone["witness"]["point_mm"][2] <= 10.0


def _touching_boxes() -> Any:
    """Two 10 mm cubes, one on the other, as one compound that fuses nothing: the top face of the lower and the bottom
    face of the upper are one square, each of whose points lies on two faces."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    whole, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(whole)
    for z in (0.0, 10.0):
        builder.Add(whole, BRepPrimAPI_MakeBox(gp_Pnt(0, 0, z), 10.0, 10.0, 10.0).Shape())
    return whole


def test_a_face_with_no_point_on_it_alone_has_no_witness_and_is_refused_when_chosen(
    studies: Callable[..., Study],
) -> None:
    stacked = studies(_touching_boxes())
    rows = stacked.rows()
    bare = [row["face"] for row in rows if "witness" not in row]
    assert len(rows) == 12
    assert len(bare) == 2, rows
    assert all(row["type"] == "plane" for row in rows)
    finding = stacked.refused(
        {"kind": "features", "features": {"seam": {"kind": "plane_face", "faces": bare[:1]}}}
    )
    assert finding["code"] == "kernel.query_invalid"
    assert finding["message"] == (
        f"seam: the kernel found no point that lies on face {bare[0]} alone, so it can't cite it"
    )
    held = next(row["face"] for row in rows if "witness" in row)
    assert (
        _written(stacked, {"side": {"kind": "plane_face", "faces": [held]}})["side"]["kind"] == "plane_face"
    )


def _write_two_roots(shape: Any, path: Path) -> None:
    """Write each solid of ``shape`` as its own top-level product of one STEP file."""
    from OCP.IFSelect import IFSelect_RetDone  # noqa: PLC0415
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_SOLID  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    writer, solids = STEPControl_Writer(), TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        assert writer.Transfer(solids.Current(), STEPControl_AsIs) == IFSelect_RetDone
        solids.Next()
    assert writer.Write(str(path)) == IFSelect_RetDone


def _separated_boxes() -> Any:
    """Two 10 mm cubes 10 mm apart, as one compound."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: PLC0415
    from OCP.gp import gp_Pnt  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    whole, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(whole)
    for x in (0.0, 20.0):
        builder.Add(whole, BRepPrimAPI_MakeBox(gp_Pnt(x, 0, 0), 10.0, 10.0, 10.0).Shape())
    return whole


def test_a_step_the_build_refuses_gets_no_witness_and_no_table(studies: Callable[..., Study]) -> None:
    """The reviewer's regression: a STEP file of two top-level products, which the build refuses as an imported
    part, has a face of the first box at x 0 that a listing of all its shapes would give a witness."""
    two = studies(_separated_boxes(), _write_two_roots)
    reason = "holds 2 top-level shapes, not one"
    listed = two.refused({"kind": "face_list"})
    assert (listed["code"], reason in listed["message"]) == ("kernel.query_invalid", True), listed
    table = two.refused({"kind": "features", "features": {"side": {"kind": "plane_face", "faces": [0]}}})
    assert (table["code"], reason in table["message"]) == ("kernel.query_invalid", True), table
    side = {"support_type": "plane", "point_mm": [0.0, 5.0, 5.0], "normal": [-1.0, 0.0, 0.0]}
    built = two.build({"side": {"kind": "plane_face", "patches": [side]}})
    assert built["status"] != "pass"
    assert reason in json.dumps(built), built


def _pins() -> Any:
    """A 12 by 15 grid of 180 separate pins about z, each of radius 1 mm from z 0 to 2, turned 0.3 rad about z so that
    every coordinate of a listing is a long decimal: 540 faces, whose 180 top caps lie in the plane z 2."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform  # noqa: PLC0415
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder  # noqa: PLC0415
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    whole, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(whole)
    for row in range(12):
        for column in range(15):
            at = gp_Ax2(gp_Pnt(3.0 * column, 3.0 * row, 0.0), gp_Dir(0, 0, 1))
            builder.Add(whole, BRepPrimAPI_MakeCylinder(at, 1.0, 2.0).Shape())
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0.3)
    return BRepBuilderAPI_Transform(whole, turn, True).Shape()


def test_a_page_and_a_table_fit_the_least_reply_a_host_may_negotiate(studies: Callable[..., Study]) -> None:
    pins = studies(_pins())
    whole = pins.values({"kind": "face_list", "limit": MOST_PAGE})["face_list"]
    assert len(framing.dumps(whole)) > LEAST_MESSAGE_BYTES, (
        "the page this test needs is larger than the reply"
    )
    caps = [row["face"] for row in whole if row["type"] == "plane" and row["witness"]["normal"][2] > 0.5][:64]
    chosen = {f"cap_{n}": {"kind": "plane_face", "faces": caps} for n in range(16)}
    assert set(pins.values({"kind": "features", "features": chosen})) == {"toml"}, "the table holds"
    with provider(pins.project, pins.scratch, limit=LEAST_MESSAGE_BYTES) as least:
        pins._host = least
        page = pins.values({"kind": "face_list", "limit": MOST_PAGE})
        assert 0 < len(page["face_list"]) < MOST_PAGE
        assert page["face_list"] == whole[: len(page["face_list"])]
        after = pins.values({"kind": "face_list", "first": len(page["face_list"]), "limit": 1})["face_list"]
        assert after == [whole[len(page["face_list"])]]
        finding = pins.refused({"kind": "features", "features": chosen})
        assert finding["code"] == "kernel.query_invalid"
        assert "write fewer features or faces at a time" in finding["message"]
        pins._host = None


REFUSED = [
    (
        "a kind the face doesn't hold",
        lambda t: {"bore": {"kind": "bore", "faces": [t.face("cylinder", 10.0)]}},
        "it isn't a bore",
    ),
    (
        "a face the file lacks",
        lambda t: {"top": {"kind": "plane_face", "faces": [99]}},
        "the STEP file has no face 99, it has 4",
    ),
    (
        "a lead_in of a kind with none",
        lambda t: {"top": {"kind": "plane_face", "faces": [0], "lead_in": [0]}},
        "a plane_face has no lead_in faces, only a bore has",
    ),
    (
        "a lead_in of a face it doesn't carry",
        lambda t: {"bore": {"kind": "bore", "faces": [0], "lead_in": [1]}},
        "lead_in names face 1, which isn't one of its faces",
    ),
]


@pytest.mark.parametrize(("name", "features", "message"), REFUSED)
def test_a_table_the_build_would_refuse_is_refused_with_its_reason(
    tube: Study, name: str, features: Any, message: str
) -> None:
    finding = tube.refused({"kind": "features", "features": features(tube)})
    assert finding["code"] == "kernel.query_invalid", name
    assert message in finding["message"]
