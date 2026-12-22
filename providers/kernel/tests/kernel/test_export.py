# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``kernel/export`` hook (spec 016, FR-029 to FR-033, FR-065, FR-070; bead bhn-3bcme). Each case drives the real
provider over the protocol with the real kernel (``task kernel-test -- cadquery|build123d``), on STEP files this suite
writes with the provider's own writer. The part geometry comes in the request, as the host sends it from a version's
snapshot, with each part's colour and material from that version's record, and the provider reads nothing from the
project.

The prototype's ``test_a_colour_or_material_change_stales_the_3mf_artifact_of_that_part_and_a_finish_change_does_not``
and ``test_the_3mf_holds_the_triangles_the_stl_holds`` are ported by name. Then the formats asked for, the bytes of
two runs, an open shape, an input the provider can't use and a host that offered no artifacts. After every request
the project and the snapshot hold the same bytes."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from _builds import SUITE
from benchhand_kernel import mesh, step, threemf
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pln, gp_Pnt
from provider_driver import FEATURES, Result, provider

BLOCK, PLATE = "TST-0001", "TST-0002"
RED, BLUE = "#FF0000", "#0000FF"


def box(size: tuple[float, float, float]) -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), *size).Shape()


def box_with_cavity() -> Any:
    """A 20 mm cube with a sealed 4 mm cube of void at its middle: one solid of two shells, the inner one wound into
    the void."""
    outer = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 20.0, 20.0, 20.0).Shape()
    void = BRepPrimAPI_MakeBox(gp_Pnt(8, 8, 8), 4.0, 4.0, 4.0).Shape()
    return BRepAlgoAPI_Cut(outer, void).Shape()


def open_face() -> Any:
    """A single square face: a shape with no solid, so its mesh has four open edges."""
    return BRepBuilderAPI_MakeFace(gp_Pln(), 0.0, 10.0, 0.0, 10.0).Face()


def declared(pn: str, colour: str | None = None, material: str | None = None, **more: str) -> dict[str, Any]:
    """A part's declarations as the host sends them. ``more`` are properties the contract doesn't define, such as a
    finish, which a receiver drops unread (protocol section 9)."""
    found: dict[str, Any] = {"pn": pn, **more}
    if colour is not None:
        found["colour"] = colour
    if material is not None:
        found["material"] = material
    return found


class World:
    """A project folder, a version's snapshot folder beside it, and the provider that serves both."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.project = base / "project"
        self.snapshot = base / "snapshot"
        for folder in (self.project, self.snapshot, base / "tmp"):
            folder.mkdir()
        self.runs = 0

    def part(self, pn: str, shape: Any) -> dict[str, Any]:
        """The ``PartGeometry`` of ``shape`` written into the snapshot, as the host sends it."""
        path = self.snapshot / f"{pn}.step"
        step.write_step(shape, f"{pn} part", path)
        glb = self.snapshot / f"{pn}.glb"
        glb.write_bytes(b"glTF")  # carried by the request; no export reads it
        return {
            "pn": pn,
            "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
            "glb": {"path": str(glb), "sha256": hashlib.sha256(b"glTF").hexdigest()},
            "source": "built",
        }

    def files(self) -> dict[str, str]:
        """Every file of the project and the snapshot with its sha256: the record, as far as a test can see it."""
        found = {}
        for root in (self.project, self.snapshot):
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    found[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        return found

    def out(self, run: int | None = None) -> Path:
        """The out folder of run ``run``, the last by default."""
        return self.base / f"out-{run or self.runs}"

    def request(
        self,
        geometry: list[dict[str, Any]],
        parts: list[dict[str, Any]],
        formats: tuple[str, ...] = ("stl", "3mf"),
    ) -> dict[str, Any]:
        """A ``kernel/export`` input for the next run, with one destination per part and format under its out folder,
        as the host makes them before it sends."""
        folder = self.base / f"out-{self.runs + 1}" / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        outputs = [
            {"pn": each["pn"], "format": fmt, "path": str(folder / f"{each['pn']}.{fmt}")}
            for each in parts
            for fmt in formats
        ]
        return {"geometry": geometry, "parts": parts, "formats": list(formats), "outputs": outputs}

    def export(self, request: dict[str, Any], features: tuple[str, ...] = FEATURES) -> Result:
        """One request in a provider of its own, with the record checked against change."""
        before = self.files()
        self.runs += 1
        with provider(self.project, self.base / "tmp", features) as host:
            result = host.export(self.out(), request)
        assert self.files() == before, "an export changed the record"
        return result

    def exported(self, pn: str, fmt: str, run: int | None = None) -> bytes:
        return (self.out(run) / "exports" / f"{pn}.{fmt}").read_bytes()


def test_a_colour_or_material_change_stales_the_3mf_artifact_of_that_part_and_a_finish_change_does_not(
    tmp_path: Path,
) -> None:
    """What a part's 3MF is written from is its mesh, name, material and colour. A change of colour or material gives
    that part's 3MF other bytes and leaves its STL and every other part's files as they were; a finish is no field of
    the request, so a request that carries one gives the same bytes as one that doesn't."""
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30))), world.part(PLATE, box((40, 40, 2)))]

    def run(block: dict[str, Any]) -> int:
        world.export(world.request(geometry, [block, declared(PLATE, BLUE, "PLA")]))
        return world.runs

    base = run(declared(BLOCK, RED, "PETG"))
    recoloured = run(declared(BLOCK, BLUE, "PETG"))
    remade = run(declared(BLOCK, RED, "ABS"))
    refinished = run(declared(BLOCK, RED, "PETG", finish="anodised, 10 um"))

    assert world.exported(BLOCK, "3mf", recoloured) != world.exported(BLOCK, "3mf", base)
    assert world.exported(BLOCK, "3mf", remade) != world.exported(BLOCK, "3mf", base)
    assert world.exported(BLOCK, "3mf", refinished) == world.exported(BLOCK, "3mf", base)
    for other in (recoloured, remade, refinished):
        assert world.exported(BLOCK, "stl", other) == world.exported(BLOCK, "stl", base)
        for fmt in ("stl", "3mf"):
            assert world.exported(PLATE, fmt, other) == world.exported(PLATE, fmt, base)
    written = threemf.read(world.exported(BLOCK, "3mf", recoloured))
    assert (written.objects[0].name, written.metadata) == (BLOCK, {"benchhand:material": "PETG"})


def test_the_3mf_holds_the_triangles_the_stl_holds(tmp_path: Path) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]

    result = world.export(world.request(geometry, [declared(BLOCK, RED, "PETG")]))

    stl = mesh.read_stl(world.exported(BLOCK, "stl"))
    (package,) = threemf.read(world.exported(BLOCK, "3mf")).objects
    assert mesh.same_triangles((package.vertices, package.triangles), stl) is None
    report = mesh.measure(*stl)
    assert (report.triangles, report.closed, report.outward) == (12, True, True)
    assert report.volume_mm3 == 6000.0
    assert result.result["output"]["checks"] == [
        {"pn": BLOCK, "format": "3mf", "closed": True, "outward": True},
        {"pn": BLOCK, "format": "stl", "closed": True, "outward": True},
    ]
    assert result.result["coverage"] == {"status": "pass"}


def test_a_solid_with_a_sealed_cavity_passes_its_mesh_check(tmp_path: Path) -> None:
    """The cavity's walls face into the void, so its shell's signed volume is negative, as a correct solid's is."""
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box_with_cavity())]

    result = world.export(world.request(geometry, [declared(BLOCK)]))

    report = mesh.measure(*mesh.read_stl(world.exported(BLOCK, "stl")))
    assert (report.shells, report.closed, report.outward) == (2, True, True)
    assert report.volume_mm3 == pytest.approx(8000.0 - 64.0)
    assert result.result["coverage"] == {"status": "pass"}
    assert [
        (each["format"], each["closed"], each["outward"]) for each in result.result["output"]["checks"]
    ] == [
        ("3mf", True, True),
        ("stl", True, True),
    ]


def test_each_file_is_listed_at_its_destination_with_its_digest_and_as_an_artifact(tmp_path: Path) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]
    request = world.request(geometry, [declared(BLOCK)])

    result = world.export(request)

    files = result.result["output"]["files"]
    assert [(each["pn"], each["format"]) for each in files] == [(BLOCK, "3mf"), (BLOCK, "stl")]
    for each in files:
        data = Path(each["path"]).read_bytes()
        assert (each["sha256"], each["bytes"]) == (hashlib.sha256(data).hexdigest(), len(data))
        assert Path(each["path"]) == world.out() / "exports" / f"{BLOCK}.{each['format']}"
    assert {(each["path"], each["role"]) for each in result.result["artifacts"]} == {
        (each["path"], f"export-{each['format']}") for each in files
    }
    assert result.result["output"]["kernel"]["name"] == SUITE


def test_only_the_formats_asked_for_are_written_and_checked(tmp_path: Path) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]

    result = world.export(world.request(geometry, [declared(BLOCK, RED)], ("stl",)))

    assert sorted(path.name for path in (world.out() / "exports").iterdir()) == [f"{BLOCK}.stl"]
    assert [(each["pn"], each["format"]) for each in result.result["output"]["checks"]] == [(BLOCK, "stl")]


def test_two_exports_of_one_part_give_the_same_bytes(tmp_path: Path) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]
    parts = [declared(BLOCK, RED, "PETG")]

    world.export(world.request(geometry, parts))
    world.export(world.request(geometry, parts))

    for fmt in ("stl", "3mf"):
        assert world.exported(BLOCK, fmt, 1) == world.exported(BLOCK, fmt, 2)


def test_an_open_shape_fails_its_mesh_check_by_the_condition_it_breaks_and_its_files_are_still_listed(
    tmp_path: Path,
) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, open_face())]

    result = world.export(world.request(geometry, [declared(BLOCK)], ("stl",)))

    assert result.result["coverage"] == {
        "status": "fail",
        "reason": f"the stl of {BLOCK} breaks closed, outward",
    }
    (check,) = result.result["output"]["checks"]
    assert (check["pn"], check["format"], check["closed"]) == (BLOCK, "stl", False)
    assert check["crack"].startswith("4 edges aren't shared by two triangles")
    assert [each["format"] for each in result.result["output"]["files"]] == ["stl"]


def test_a_geometry_file_that_is_missing_or_differs_from_its_digest_gives_its_code_and_writes_nothing(
    tmp_path: Path,
) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]
    Path(geometry[0]["step"]["path"]).write_bytes(b"not the file that was hashed")

    changed = world.export(world.request(geometry, [declared(BLOCK)]))
    Path(geometry[0]["step"]["path"]).unlink()
    missing = world.export(world.request(geometry, [declared(BLOCK)]))

    assert changed.result["coverage"]["status"] == missing.result["coverage"]["status"] == "unknown"
    assert changed.result["coverage"]["reason"].startswith("kernel.geometry_mismatch: ")
    assert missing.result["coverage"]["reason"].startswith("kernel.input_missing: ")
    for result in (changed, missing):
        assert (result.result["artifacts"], result.result["output"]["files"]) == ([], [])
    assert not list(world.out().rglob("*.stl"))


def test_a_host_that_offered_no_artifacts_gets_unknown_and_no_file(tmp_path: Path) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]

    result = world.export(world.request(geometry, [declared(BLOCK)]), features=("progress", "project-root"))

    assert result.result["coverage"] == {
        "status": "unknown",
        "reason": "no mesh file was written: the host did not negotiate the artifacts feature",
    }
    assert result.result["artifacts"] == []
    assert not list(world.out().rglob("*.3mf"))


def test_a_request_whose_outputs_miss_a_format_is_refused_before_any_file_is_written(tmp_path: Path) -> None:
    world = World(tmp_path)
    geometry = [world.part(BLOCK, box((10, 20, 30)))]
    request = world.request(geometry, [declared(BLOCK)])
    request["outputs"] = request["outputs"][:1]

    result = world.export(request)

    assert result.result["coverage"] == {
        "status": "unknown",
        "reason": "kernel.export_failed: the request's outputs aren't one destination per part and format",
    }
    assert not list(world.out().rglob("*.stl")) and not list(world.out().rglob("*.3mf"))
