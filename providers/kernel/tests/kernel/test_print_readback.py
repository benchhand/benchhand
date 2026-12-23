# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The print orientation of ``kernel/export`` and ``fdm.print_readback`` (design-v8.7 §6 FDM, C-12; M3.20a). Each
case runs in the provider's environment (``task kernel-test -- build123d``): the provider exports a real part, and
lib3mf and trimesh read its files back.

A part with a rotation gets an STL turned by it and a 3MF that keeps the mesh and carries the rotation as its build
item's transform, and both read back as a pass. Then C-12's cases, each a generated file changed in one way, each
failing by the field it breaks; and a host without lib3mf, where the readback is unknown and never a pass."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelExportOutput
from benchhand_core.process.fdm import FdmPlugin
from benchhand_core.process.fdm import readback as fdm_readback
from benchhand_core.process.plugin import Part
from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
from benchhand_core.providers.manifests import load_manifest
from benchhand_kernel import export, mesh, print_readback, rotation, step, threemf
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from provider_driver import provider

if os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d":
    pytest.skip("lib3mf and trimesh are in the build123d lock only", allow_module_level=True)

PN = "TST-0001"
TURNED = {"axis": [1, 0, 0], "deg": 90}
TURNED_TRANSFORM = "1.000000 0.000000 0.000000 0.000000 0.000000 1.000000 0.000000 -1.000000 0.000000 0.000000 0.000000 0.000000"
SIZE = (10.0, 20.0, 30.0)
MANIFEST = Path(__file__).resolve().parents[2] / "manifests" / "kernel-build123d.toml"


def box() -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), *SIZE).Shape()


def prepared(base: Path, part: dict[str, Any]) -> dict[str, Any]:
    """The ``kernel/export`` input of the box as ``part`` declares it, its STEP in a snapshot under ``base``, its
    files under ``base/out/exports``."""
    project, snapshot, out = base / "project", base / "snapshot", base / "out"
    for folder in (project, snapshot, base / "tmp", out / "exports"):
        folder.mkdir(parents=True)
    path = snapshot / f"{PN}.step"
    step.write_step(box(), "box", path)
    (snapshot / f"{PN}.glb").write_bytes(b"glTF")
    geometry = {
        "pn": PN,
        "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
        "glb": {"path": str(snapshot / f"{PN}.glb"), "sha256": hashlib.sha256(b"glTF").hexdigest()},
        "source": "built",
    }
    request = {
        "geometry": [geometry],
        "parts": [part],
        "formats": ["stl", "3mf"],
        "outputs": [
            {"pn": PN, "format": fmt, "path": str(out / "exports" / f"{PN}.{fmt}")} for fmt in ("stl", "3mf")
        ],
    }
    return request


def export_box(base: Path, part: dict[str, Any]) -> dict[str, Any]:
    """The result of exporting the box as ``part`` declares it, through the provider."""
    request = prepared(base, part)
    with provider(base / "project", base / "tmp") as host:
        return host.export(base / "out", request).result


@pytest.fixture(scope="module")
def turned(tmp_path_factory: pytest.TempPathFactory) -> tuple[bytes, bytes, dict[str, Any]]:
    """The STL and the 3MF of the box exported turned 90° about x, and the result that wrote them."""
    base = tmp_path_factory.mktemp("turned")
    result = export_box(base, {"pn": PN, "rotation": TURNED})
    exports = base / "out" / "exports"
    return (exports / f"{PN}.stl").read_bytes(), (exports / f"{PN}.3mf").read_bytes(), result


def expected() -> print_readback.Expected:
    turn = rotation.matrix(TURNED["axis"], TURNED["deg"])
    assert turn is not None
    return export.readback_expected(box(), turn)


def _bounds(vertices: list[tuple[float, float, float]]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    return tuple(min(each[i] for each in vertices) for i in range(3)), tuple(
        max(each[i] for each in vertices) for i in range(3)
    )


def test_a_turned_part_has_its_stl_turned_and_its_3mf_placed_by_the_rotation_and_both_read_back(
    turned: tuple[bytes, bytes, dict[str, Any]],
) -> None:
    stl, package, result = turned
    model = threemf.read(package)
    assert [each.transform for each in model.build] == [TURNED_TRANSFORM]
    assert _bounds(model.objects[0].vertices) == ((0.0, 0.0, 0.0), (10.0, 20.0, 30.0))
    assert _bounds(mesh.read_stl(stl)[0]) == ((0.0, -30.0, 0.0), (10.0, 0.0, 20.0))
    assert result["coverage"] == {"status": "pass"}
    assert result["output"]["readback"] == [{"pn": PN, "status": "pass", "failures": []}]


def test_a_part_without_a_rotation_is_exported_as_modelled_with_no_transform(tmp_path: Path) -> None:
    result = export_box(tmp_path, {"pn": PN})
    package = (tmp_path / "out" / "exports" / f"{PN}.3mf").read_bytes()
    assert [each.transform for each in threemf.read(package).build] == [None]
    assert _bounds(mesh.read_stl((tmp_path / "out" / "exports" / f"{PN}.stl").read_bytes())[0]) == (
        (0.0, 0.0, 0.0),
        (10.0, 20.0, 30.0),
    )
    assert result["output"]["readback"] == [{"pn": PN, "status": "pass", "failures": []}]


def test_a_rotation_about_an_axis_of_no_length_is_refused_and_writes_nothing(tmp_path: Path) -> None:
    result = export_box(tmp_path, {"pn": PN, "rotation": {"axis": [0, 0, 0], "deg": 90}})
    assert result["coverage"] == {
        "status": "unknown",
        "reason": f"kernel.export_failed: the rotation of {PN} is about an axis of no length",
    }
    assert result["output"]["files"] == result["output"]["readback"] == []
    assert sorted((tmp_path / "out" / "exports").iterdir()) == []


def _model_edited(package: bytes, edit: Callable[[str], str]) -> bytes:
    """``package`` with its model part rewritten by ``edit``."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package)) as source, zipfile.ZipFile(out, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            target.writestr(
                name, edit(data.decode("utf-8")).encode("utf-8") if name == threemf.MODEL_PART else data
            )
    return out.getvalue()


def _stl_edited(stl: bytes, edit: Callable[[list[Any], list[Any]], tuple[list[Any], list[Any]]]) -> bytes:
    vertices, triangles = mesh.read_stl(stl)
    return export.stl_bytes(*edit(list(vertices), list(triangles)))


def _rediagonal(vertices: list[Any], triangles: list[Any]) -> tuple[list[Any], list[Any]]:
    """The mesh with one of the box's square faces split along its other diagonal: the same closed, outward box,
    with two triangles the 3MF doesn't hold."""
    first = triangles[0]
    for index, other in enumerate(triangles[1:], start=1):
        shared = set(first) & set(other)
        if len(shared) == 2:
            a = next(each for each in first if each not in shared)
            d = next(each for each in other if each not in shared)
            b, c = (first[(first.index(a) + step) % 3] for step in (1, 2))
            rest = [each for position, each in enumerate(triangles) if position not in (0, index)]
            return vertices, [*rest, (a, b, d), (a, d, c)]
    raise AssertionError("no two triangles of the box share an edge")


INCH = ('unit="millimeter"', 'unit="inch"')
CASES: dict[str, tuple[Callable[[bytes, bytes], tuple[bytes, bytes]], list[str]]] = {
    "a 3MF rewritten in inches": (
        lambda stl, package: (stl, _model_edited(package, lambda text: text.replace(*INCH))),
        ["3mf.unit"],
    ),
    "a 3MF with a second build item": (
        lambda stl, package: (
            stl,
            _model_edited(package, lambda text: text.replace("</build>", '<item objectid="1"/></build>')),
        ),
        ["3mf.build_items"],
    ),
    "a 3MF whose transform isn't the hinted orientation": (
        lambda stl, package: (
            stl,
            _model_edited(package, lambda text: text.replace(f' transform="{TURNED_TRANSFORM}"', "")),
        ),
        ["3mf.transform"],
    ),
    "an STL with one face removed": (
        lambda stl, package: (_stl_edited(stl, lambda v, t: (v, t[1:])), package),
        ["stl.closed", "stl.triangles"],
    ),
    "an STL with one face flipped": (
        lambda stl, package: (_stl_edited(stl, lambda v, t: (v, [t[0][::-1], *t[1:]])), package),
        ["stl.winding", "stl.triangles"],
    ),
    "an STL moved 0.01 mm from its 3MF": (
        lambda stl, package: (
            _stl_edited(stl, lambda v, t: ([(x + 0.01, y, z) for x, y, z in v], t)),
            package,
        ),
        ["stl.bounds", "stl.triangles"],
    ),
    "an STL whose triangles differ from the 3MF's": (
        lambda stl, package: (_stl_edited(stl, _rediagonal), package),
        ["stl.triangles"],
    ),
    "an STL with a corner that is not a number": (
        lambda stl, package: (
            _stl_edited(stl, lambda v, t: ([(float("nan"), v[0][1], v[0][2]), *v[1:]], t)),
            package,
        ),
        ["stl.read"],
    ),
    "an STL with every face reversed": (
        lambda stl, package: (_stl_edited(stl, lambda v, t: (v, [each[::-1] for each in t])), package),
        ["stl.volume", "stl.triangles"],
    ),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_print_file_changed_in_one_way_fails_the_readback_by_the_field_it_breaks(
    case: str, turned: tuple[bytes, bytes, dict[str, Any]]
) -> None:
    change, fields = CASES[case]
    stl, package = change(*turned[:2])
    found = print_readback.read_back(PN, stl, package, expected())
    assert found["status"] == "fail"
    assert [each["field"] for each in found["failures"]] == fields


def test_the_files_as_written_read_back_as_a_pass(turned: tuple[bytes, bytes, dict[str, Any]]) -> None:
    assert print_readback.read_back(PN, turned[0], turned[1], expected()) == {
        "pn": PN,
        "status": "pass",
        "failures": [],
    }


def test_a_3mf_whose_volume_is_not_the_steps_fails_the_volume(
    turned: tuple[bytes, bytes, dict[str, Any]],
) -> None:
    """The STEP of a box 1 % larger: the 3MF's 6000 mm3 is past both 0.1 % and the area times the deflection."""
    larger = print_readback.Expected(expected().rotation, 6060.0, expected().volume_tolerance_mm3)
    found = print_readback.read_back(PN, turned[0], turned[1], larger)
    assert [each["field"] for each in found["failures"]] == ["3mf.volume"]


def test_without_lib3mf_the_readback_is_unknown_with_oracle_missing_and_never_a_pass(
    turned: tuple[bytes, bytes, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux arm64 has no lib3mf wheel: the import fails as it does there."""
    monkeypatch.setitem(sys.modules, "lib3mf", None)
    assert print_readback.read_back(PN, turned[0], turned[1], expected()) == {
        "pn": PN,
        "status": "unknown",
        "failures": [],
        "reason": "readback.oracle_missing",
    }


def test_a_hinted_fdm_part_exports_through_the_real_host_and_its_print_readback_passes(
    tmp_path: Path,
) -> None:
    """M3.6's hinted orientation becomes the export's rotation; the real host starts the provider from its shipped
    manifest, checks the files it lists as it copies them, and the readback the provider sends back makes
    ``fdm.print_readback`` pass."""
    hinted = Part(
        PN,
        PartFile.model_validate(
            {
                "title": "Box",
                "supply": "make",
                "material": "petg",
                "process": "fdm",
                "hints": {"fdm": {"orientation": TURNED}},
            }
        ),
    )
    rotations = [
        fdm_readback.export_rotation(each.arguments["orientation"])
        for each in FdmPlugin().outputs(hinted, None, None, {})
    ]
    assert rotations == [{"axis": [1.0, 0.0, 0.0], "deg": 90.0}] * 2  # the 3MF's and the STL's
    request = prepared(tmp_path, {"pn": PN, "rotation": rotations[0]})
    connection = start_provider(
        load_manifest(MANIFEST), [sys.executable, "-m", "benchhand_kernel"], project_root=tmp_path / "project"
    )
    assert not isinstance(connection, ProviderFailure), connection
    try:
        params = {"projectRoot": str(tmp_path / "project"), "outDir": str(tmp_path / "out"), "input": request}
        found = call_hook([connection], HookRequest("kernel", "export", params)).result(timeout=300)
    finally:
        connection.close()
    assert found.failure is None, found.failure
    assert found.coverage == "pass"
    assert found.result is not None
    output = KernelExportOutput.model_validate(found.result["output"])
    assert sorted((each.name, each.role) for each in found.artifacts) == [
        ("exports/TST-0001.3mf", "export-3mf"),
        ("exports/TST-0001.stl", "export-stl"),
    ]
    package = next(each.data for each in found.artifacts if each.role == "export-3mf")
    assert [each.transform for each in threemf.read(package).build] == [TURNED_TRANSFORM]
    result = fdm_readback.print_readback(PN, output.readback)
    assert (result.check, result.status.value, result.reason) == ("fdm.print_readback", "pass", None)
