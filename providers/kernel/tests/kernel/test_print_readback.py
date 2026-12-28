# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The print orientation of ``kernel/export`` and ``fdm.print_readback`` (design-v8.7 §6 FDM, C-12; M3.20a). Each
case runs in the provider's environment (``task kernel-test -- build123d``): the provider exports a real part, and
lib3mf and trimesh read its files back.

A part with a rotation gets an STL turned by it and a 3MF that keeps the mesh and carries the rotation as its build
item's transform, and both read back as a pass. Then C-12's cases, each a generated file changed in one way, each
failing by the field it breaks; pairs exported from a wrong shape, which agree with each other and fail against the
intended STEP, among them a bore left out and a plate's holes turned, whose volume, centre and bounds agree, and a
filled hole beside a distant body; a 3MF whose transform is a little off; the readback's limits and its bounded
comparison; a part far from the origin, turned; a part exported in one format, which
earns no readback; and a Linux arm64 host, where build123d's ``py-lib3mf`` is installed and the readback is unknown
and never a pass. The cases that read files back with lib3mf don't run on Linux arm64, which has no lib3mf; the
arm64 workflow runs the module there (``.github/workflows/print-oracles.yml``)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import math
import os
import platform
import sys
import zipfile
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelExportOutput, KernelPrintReadback
from benchhand_core.process.fdm import FdmPlugin
from benchhand_core.process.fdm import readback as fdm_readback
from benchhand_core.process.plugin import Part
from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
from benchhand_core.providers.manifests import load_manifest
from benchhand_kernel import (
    export,
    glb,
    mesh,
    print_bodies,
    print_bound,
    print_readback,
    print_shapes,
    readback,
    rotation,
    step,
    threemf,
)
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.TopoDS import TopoDS_Compound
from provider_driver import Host, provider
from repo_support import CHECKOUT

if os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d":
    pytest.skip("lib3mf and trimesh are in the build123d lock only", allow_module_level=True)

LINUX_ARM64 = sys.platform == "linux" and platform.machine().lower() in {"aarch64", "arm64"}
needs_oracle = pytest.mark.skipif(LINUX_ARM64, reason="Linux arm64 has no lib3mf: its readback is unknown")

PN = "TST-0001"
TURNED = {"axis": [1, 0, 0], "deg": 90}
TURNED_TRANSFORM = "1.000000 0.000000 0.000000 0.000000 0.000000 1.000000 0.000000 -1.000000 0.000000 0.000000 0.000000 0.000000"
SIZE = (10.0, 20.0, 30.0)
MANIFEST = CHECKOUT / "providers" / "kernel" / "manifests" / "kernel-build123d.toml"
PASS = {"pn": PN, "status": "pass", "failures": []}


def box(size: tuple[float, float, float] = SIZE, at: tuple[float, float, float] = (0, 0, 0)) -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(*at), *size).Shape()


def cylinder(radius: float, height: float, at: tuple[float, float, float] = (0, 0, 0)) -> Any:
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*at), gp_Dir(0, 0, 1)), radius, height).Shape()


def filleted_cylinder(diameter: float, fillet: float, height: float = 20.0) -> Any:
    """A cylinder ``diameter`` across and ``height`` high with its top edge rounded by ``fillet``: a torus face."""
    solid = cylinder(diameter / 2, height)
    rounded = BRepFilletAPI_MakeFillet(solid)
    for edge in glb.sub_shapes(solid, "Edge"):
        curve = BRepAdaptor_Curve(edge)
        if abs(curve.Value(curve.FirstParameter()).Z() - height) < 1e-9:
            rounded.Add(fillet, edge)
    return rounded.Shape()


def moved(shape: Any, trsf: gp_Trsf) -> Any:
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def scaled(shape: Any, factor: float) -> Any:
    trsf = gp_Trsf()
    trsf.SetScale(gp_Pnt(0, 0, 0), factor)
    return moved(shape, trsf)


def compound(*shapes: Any) -> Any:
    found, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(found)
    for each in shapes:
        builder.Add(found, each)
    return found


def plate() -> Any:
    """A 100 by 100 by 2 mm plate."""
    return box((100.0, 100.0, 2.0))


def holed_plate() -> Any:
    """The plate with a through hole of radius 5 mm at its centre: 19,843 mm3, where an area times the deflection
    would admit 1,035 mm3."""
    return BRepAlgoAPI_Cut(plate(), cylinder(5.0, 4.0, (50.0, 50.0, -1.0))).Shape()


def small_body() -> Any:
    """A separate 5 by 5 by 4 mm body above the plate."""
    return box((5.0, 5.0, 4.0), (10.0, 10.0, 5.0))


def ell() -> Any:
    """An asymmetric L, off the origin."""
    return BRepAlgoAPI_Fuse(
        box((30.0, 10.0, 10.0), (20.0, 30.0, 5.0)), box((10.0, 25.0, 10.0), (20.0, 30.0, 5.0))
    ).Shape()


def mirrored_ell() -> Any:
    """The L mirrored across the middle of its bounding box: the same box and volume, another part."""
    trsf = gp_Trsf()
    trsf.SetMirror(gp_Ax2(gp_Pnt(35.0, 0, 0), gp_Dir(1, 0, 0)))
    return moved(ell(), trsf)


def turned_ell() -> Any:
    """The L turned a quarter about z before it is placed."""
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 1.5707963267948966)
    return moved(ell(), trsf)


def bored_cylinder() -> Any:
    """A cylinder 20 mm across and 20 mm high with a through bore 1 mm across on its axis: a mesh without the bore
    is within its curved area's volume allowance, and has its centre and bounds."""
    return BRepAlgoAPI_Cut(cylinder(10.0, 20.0), cylinder(0.5, 22.0, (0.0, 0.0, -1.0))).Shape()


def two_holed_plate() -> Any:
    """A 60 by 60 by 2 mm plate centred on the z axis with two 10 mm square through holes at x = ±15 mm."""
    holes = [box((10.0, 10.0, 4.0), (x, -5.0, -1.0)) for x in (-20.0, 10.0)]
    return BRepAlgoAPI_Cut(
        BRepAlgoAPI_Cut(box((60.0, 60.0, 2.0), (-30.0, -30.0, 0.0)), holes[0]).Shape(), holes[1]
    ).Shape()


def quarter_turned(shape: Any) -> Any:
    """``shape`` turned a quarter about the z axis before it is placed."""
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 1.5707963267948966)
    return moved(shape, trsf)


def distant_box() -> Any:
    """A 5 by 5 by 4 mm box at x = 50,000 mm, its corners whole numbers."""
    return box((5.0, 5.0, 4.0), (50_000.0, 0.0, 0.0))


def prepared(
    base: Path, part: dict[str, Any], shape: Any = None, formats: tuple[str, ...] = ("stl", "3mf")
) -> dict[str, Any]:
    """The ``kernel/export`` input of ``shape`` (the box by default) as ``part`` declares it, its STEP in a snapshot
    under ``base``, its files under ``base/out/exports``."""
    project, snapshot, out = base / "project", base / "snapshot", base / "out"
    for folder in (project, snapshot, base / "tmp", out / "exports"):
        folder.mkdir(parents=True)
    path = snapshot / f"{PN}.step"
    step.write_step(box() if shape is None else shape, "part", path)
    (snapshot / f"{PN}.glb").write_bytes(b"glTF")
    geometry = {
        "pn": PN,
        "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
        "glb": {"path": str(snapshot / f"{PN}.glb"), "sha256": hashlib.sha256(b"glTF").hexdigest()},
        "source": "built",
    }
    return {
        "geometry": [geometry],
        "parts": [part],
        "formats": list(formats),
        "outputs": [
            {"pn": PN, "format": fmt, "path": str(out / "exports" / f"{PN}.{fmt}")} for fmt in formats
        ],
    }


def export_box(base: Path, part: dict[str, Any], shape: Any = None) -> dict[str, Any]:
    """The result of exporting ``shape`` (the box by default) as ``part`` declares it, through the provider."""
    request = prepared(base, part, shape)
    with provider(base / "project", base / "tmp") as host:
        return host.export(base / "out", request).result


def files(base: Path) -> tuple[bytes, bytes]:
    exports = base / "out" / "exports"
    return (exports / f"{PN}.stl").read_bytes(), (exports / f"{PN}.3mf").read_bytes()


@pytest.fixture(scope="module")
def turned(tmp_path_factory: pytest.TempPathFactory) -> tuple[bytes, bytes, dict[str, Any]]:
    """The STL and the 3MF of the box exported turned 90° about x, and the result that wrote them."""
    base = tmp_path_factory.mktemp("turned")
    result = export_box(base, {"pn": PN, "rotation": TURNED})
    return (*files(base), result)


def matrix(stated: dict[str, Any] | None) -> rotation.Matrix:
    if stated is None:
        return rotation.IDENTITY
    turn = rotation.matrix(stated["axis"], stated["deg"])
    assert turn is not None
    return turn


def expected(shape: Any = None, stated: dict[str, Any] | None = TURNED) -> print_readback.Expected:
    return export.readback_expected(box() if shape is None else shape, matrix(stated))


def _bounds(vertices: list[tuple[float, float, float]]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    return tuple(min(each[i] for each in vertices) for i in range(3)), tuple(
        max(each[i] for each in vertices) for i in range(3)
    )


@needs_oracle
def test_a_turned_part_has_its_stl_turned_and_its_3mf_placed_by_the_rotation_and_both_read_back(
    turned: tuple[bytes, bytes, dict[str, Any]],
) -> None:
    stl, package, result = turned
    model = threemf.read(package)
    assert [each.transform for each in model.build] == [TURNED_TRANSFORM]
    assert _bounds(model.objects[0].vertices) == ((0.0, 0.0, 0.0), (10.0, 20.0, 30.0))
    assert _bounds(mesh.read_stl(stl)[0]) == ((0.0, -30.0, 0.0), (10.0, 0.0, 20.0))
    assert result["coverage"] == {"status": "pass"}
    assert result["output"]["readback"] == [PASS]


@needs_oracle
def test_a_part_without_a_rotation_is_exported_as_modelled_with_no_transform(tmp_path: Path) -> None:
    result = export_box(tmp_path, {"pn": PN})
    stl, package = files(tmp_path)
    assert [each.transform for each in threemf.read(package).build] == [None]
    assert _bounds(mesh.read_stl(stl)[0]) == ((0.0, 0.0, 0.0), (10.0, 20.0, 30.0))
    assert result["output"]["readback"] == [PASS]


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
        ["3mf.transform", "stl.bounds", "stl.triangles"],
    ),
    "an STL with one face removed": (
        lambda stl, package: (_stl_edited(stl, lambda v, t: (v, t[1:])), package),
        ["stl.closed", "stl.bodies", "stl.triangles"],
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
        ["stl.bodies", "stl.bounds", "stl.triangles"],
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
        ["stl.volume", "stl.bodies", "stl.triangles"],
    ),
}


@needs_oracle
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_print_file_changed_in_one_way_fails_the_readback_by_the_field_it_breaks(
    case: str, turned: tuple[bytes, bytes, dict[str, Any]]
) -> None:
    change, fields = CASES[case]
    stl, package = change(*turned[:2])
    found = print_readback.read_back(PN, stl, package, expected())
    assert found["status"] == "fail"
    assert [each["field"] for each in found["failures"]] == fields


@needs_oracle
def test_the_files_as_written_read_back_as_a_pass(turned: tuple[bytes, bytes, dict[str, Any]]) -> None:
    assert print_readback.read_back(PN, turned[0], turned[1], expected()) == PASS


@pytest.fixture(scope="module")
def exporter(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Callable[..., tuple[bytes, bytes, dict[str, Any]]]]:
    """Exports a shape with a rotation through one provider, and gives its STL, its 3MF and the result."""
    base = tmp_path_factory.mktemp("shapes")
    (base / "project").mkdir()
    (base / "tmp").mkdir()
    made = iter(range(1_000_000))
    with provider(base / "project", base / "tmp") as host:

        def run(shape: Any, stated: dict[str, Any] | None = TURNED) -> tuple[bytes, bytes, dict[str, Any]]:
            return _export_with(host, base / f"export-{next(made)}", shape, stated)

        yield run


def _export_with(
    host: Host, base: Path, shape: Any, stated: dict[str, Any] | None
) -> tuple[bytes, bytes, dict[str, Any]]:
    part: dict[str, Any] = {"pn": PN} if stated is None else {"pn": PN, "rotation": stated}
    request = prepared(base, part, shape)
    result = host.export(base / "out", request).result
    return (*files(base), result)


WRONG: dict[str, tuple[Callable[[], Any], Callable[[], Any]]] = {
    "the plate's hole filled": (holed_plate, plate),
    "a separate body removed": (lambda: compound(holed_plate(), small_body()), holed_plate),
    "a separate body added": (holed_plate, lambda: compound(holed_plate(), small_body())),
    "the plate shrunk by 1 %": (holed_plate, lambda: scaled(holed_plate(), 0.99)),
    "a thin plate written in inches as millimetres": (
        lambda: box((100.0, 100.0, 0.05)),
        lambda: scaled(box((100.0, 100.0, 0.05)), 1 / 25.4),
    ),
    "the L mirrored before it is placed": (ell, mirrored_ell),
    "the L turned before it is placed": (ell, turned_ell),
    "a 1 mm bore left out of a 20 mm cylinder": (bored_cylinder, lambda: cylinder(10.0, 20.0)),
    "a plate with two holes turned a quarter about its centre": (
        two_holed_plate,
        lambda: quarter_turned(two_holed_plate()),
    ),
    "the plate's hole filled beside a distant box": (
        lambda: compound(holed_plate(), distant_box()),
        lambda: compound(plate(), distant_box()),
    ),
}


@needs_oracle
@pytest.mark.parametrize("case", sorted(WRONG))
def test_a_pair_made_from_a_wrong_shape_agrees_with_itself_and_fails_against_the_intended_step(
    case: str, exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]]
) -> None:
    """Both files come from the wrong shape, so they hold the same triangles; the readback holds each against the
    STEP the request meant, and both fail on their bodies."""
    intended, wrong = WRONG[case]
    stl, package, _ = exporter(wrong())
    found = print_readback.read_back(PN, stl, package, expected(intended()))
    fields = {each["field"] for each in found["failures"]}
    assert found["status"] == "fail"
    assert {"3mf.bodies", "stl.bodies"} <= fields
    assert not fields & {"stl.triangles", "stl.bounds", "3mf.transform"}  # the pair agrees with itself


@needs_oracle
@pytest.mark.parametrize(
    "case",
    [
        "the plate with its hole",
        "the plate and a separate body",
        "a thin plate",
        "the L",
        "a 10 mm cylinder",
        "a 20 mm cylinder with its bore",
        "a plate with two holes",
        "a cylinder turned about its own axis",
        "the plate with its hole beside a distant box",
    ],
)
def test_the_intended_shapes_and_a_real_cylinder_read_back_as_a_pass(
    case: str, exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]]
) -> None:
    """The intended shapes of the wrong pairs pass, and so does a cylinder 10 mm across and 10 mm high, whose mesh
    holds 0.114 % less than its B-rep: past the 0.1 %, within its curved area times the deflection."""
    shape = {
        "the plate with its hole": holed_plate,
        "the plate and a separate body": lambda: compound(holed_plate(), small_body()),
        "a thin plate": lambda: box((100.0, 100.0, 0.05)),
        "the L": ell,
        "a 10 mm cylinder": lambda: cylinder(5.0, 10.0),
        "a 20 mm cylinder with its bore": bored_cylinder,
        "a plate with two holes": two_holed_plate,
        "a cylinder turned about its own axis": lambda: quarter_turned(cylinder(5.0, 10.0)),
        "the plate with its hole beside a distant box": lambda: compound(holed_plate(), distant_box()),
    }[case]()
    _, _, result = exporter(shape)
    assert result["output"]["readback"] == [PASS]


@needs_oracle
def test_a_distant_body_widens_no_other_bodys_allowance_so_a_filled_hole_beside_it_fails_on_its_volume(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """Filling the plate's hole adds 157 mm3 and keeps its centre and bounds. A box at x = 50,000 mm rounds to about
    0.01 mm in the files' 32-bit floats; taken for the plate too, that would admit 214 mm3. Each shell takes its own,
    so the 3MF's whole volume fails as well as each file's bodies."""
    stl, package, _ = exporter(compound(plate(), distant_box()))
    found = print_readback.read_back(PN, stl, package, expected(compound(holed_plate(), distant_box())))
    assert found["status"] == "fail"
    assert {"3mf.volume", "3mf.bodies", "stl.bodies"} <= {each["field"] for each in found["failures"]}


@needs_oracle
def test_a_pair_the_bounded_comparison_cant_judge_is_unknown_with_not_compared_and_never_a_pass(
    turned: tuple[bytes, bytes, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past the comparison's work, the files' bodies can't be held to the STEP in space, so the readback is unknown,
    and ``fdm.print_readback`` with it."""
    monkeypatch.setattr(print_shapes, "MAX_WORK", 0)
    found = print_readback.read_back(PN, turned[0], turned[1], expected())
    assert found == {"pn": PN, "status": "unknown", "failures": [], "reason": "readback.not_compared"}
    result = fdm_readback.print_readback(PN, [KernelPrintReadback.model_validate(found)])
    assert (result.status.value, result.reason) == ("unknown", "readback.not_compared")


FILLETED = [(diameter, fillet) for diameter in (60.0, 75.0, 90.0) for fillet in (0.8, 1.0, 1.2)]
"""Cylinders 60 to 90 mm across with a 0.8 to 1.2 mm top fillet. The reference mesh of each lies past its budget
from the fillet's torus, by 0.056 to 0.108 mm, so the readback measures that face on the B-rep. The export's own
mesh lies up to 0.25 mm from the torus by the bound (``print_bound``), past the reach on most of them, and how far
depends on the host's mesher: macOS arm64 meshes the Ø60 mm cylinder's 0.8 mm fillet otherwise than Linux x86_64.
So each reads back as a pass or as unknown, and never as a fail: a reference fine enough to see that made those
false fails (M3.20, Known gaps). Where the bound can't hold the mesh, the readback is unknown, never a pass."""


@needs_oracle
@pytest.mark.parametrize("case", FILLETED)
def test_a_filleted_cylinder_reads_back_as_a_pass_or_unknown_and_never_a_false_fail(
    case: tuple[float, float], exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]]
) -> None:
    shape = filleted_cylinder(*case)
    _, _, result = exporter(shape)
    (found,) = result["output"]["readback"]
    unknown = {**PASS, "status": "unknown", "reason": "readback.not_compared"}
    assert found in (PASS, unknown)
    if any(each.doubt is not None for each in expected(shape).references):
        assert found == unknown


@needs_oracle
def test_a_fillet_left_off_fails_on_its_bodies_where_the_reference_lies_past_its_budget(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """The plain cylinder's top edge lies 0.497 mm outside the 1.2 mm fillet's torus, and within the volume
    allowance; the readback finds it on the torus itself, where the reference mesh lies past its budget."""
    stl, package, _ = exporter(cylinder(30.0, 20.0))
    found = print_readback.read_back(PN, stl, package, expected(filleted_cylinder(60.0, 1.2)))
    assert found["status"] == "fail"
    assert [each["field"] for each in found["failures"]] == ["3mf.bodies", "stl.bodies"]


LAMP_HEADS = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm-cq"
"""The lamp's LMP-0004 as kernel-cadquery builds it (``test_print_readback_cadquery.py``): ``LMP-0004.step`` at its
2.4 mm shade wall, and ``LMP-0004-wall-3.0.step`` at the 3.0 mm the rc9 smoke's build C sets."""


def lamp_head(name: str = "LMP-0004.step") -> Any:
    return step.read_shape(LAMP_HEADS / name)[1]


def test_the_vouch_doesnt_vouch_for_lmp_0004_at_its_2_4_mm_wall_whose_rim_torus_mesh_lies_past_the_reach() -> (
    None
):
    """The shade of the lamp's head is B-spline and revolution faces, 16,000 triangles of its mesh, which the bound
    holds within the 0.155 mm reach from their control nets (bhn-l0vrv); the rim torus's own mesh lies 0.170 mm from
    it, where a sample of 600 points a side misses it (bhn-iradr), and the bound can't hold it within the reach, so
    the vouch doesn't vouch for the reference. It meshes the lamp's head twice, about 3 s: a kernel-suite test, never
    a PR's."""
    (reference,) = expected(lamp_head(), None).references
    assert reference.doubt == (
        "the export's own mesh of the STEP can't be held within reach of it everywhere: face 29 (Torus) of the STEP's "
        "shell: a triangle of its mesh lies up to 0.193 mm from it by the bound, after 3 splits, beyond 0.155 mm"
    )


def test_the_vouch_vouches_for_lmp_0004_at_a_3_0_mm_wall_whose_every_face_the_bound_holds() -> None:
    """At the 3.0 mm wall the rc9 smoke's build C sets, the bound holds the export's own mesh of every face of the
    lamp's head within the 0.155 mm reach, its shade's B-spline and revolution faces too, and the mesh passes its
    comparison, so the reference is vouched for (bhn-l0vrv). It meshes the lamp's head twice, about 4 s: a
    kernel-suite test, never a PR's."""
    (reference,) = expected(lamp_head("LMP-0004-wall-3.0.step"), None).references
    assert reference.doubt is None


@needs_oracle
def test_lmp_0004s_files_at_its_2_4_mm_wall_read_unknown_with_not_compared_and_never_a_pass(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """The files the export writes of the lamp's head hold its own mesh, which the bound can't hold within the reach
    of the shade's faces, so the readback can't tell them from a wrong pair: unknown with ``readback.not_compared``, never a pass. The
    export and its readback take about 10 s: a kernel-suite test, never a PR's."""
    _, _, result = exporter(lamp_head(), None)
    assert result["output"]["readback"] == [{**PASS, "status": "unknown", "reason": "readback.not_compared"}]


@needs_oracle
def test_lmp_0004s_files_at_a_3_0_mm_wall_read_back_as_a_pass(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """At the 3.0 mm wall the bound holds the export's own mesh of the lamp's head within reach at every point, so
    the files the export writes of it read back as a pass, as the rc9 smoke's build C reads them (bhn-l0vrv). The
    export and its readback take about 10 s: a kernel-suite test, never a PR's."""
    _, _, result = exporter(lamp_head("LMP-0004-wall-3.0.step"), None)
    assert result["output"]["readback"] == [PASS]


@needs_oracle
def test_a_reference_past_its_budget_from_more_faces_than_the_readback_measures_is_unknown(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files pass while the fillet's torus is measured on the B-rep; with no face measured there, it can't be
    judged, so they read unknown."""
    stl, package, _ = exporter(filleted_cylinder(60.0, 1.2))
    assert print_readback.read_back(PN, stl, package, expected(filleted_cylinder(60.0, 1.2))) == PASS
    monkeypatch.setattr(print_shapes, "MAX_EXACT_FACES", 0)
    found = print_readback.read_back(PN, stl, package, expected(filleted_cylinder(60.0, 1.2)))
    assert found == {**PASS, "status": "unknown", "reason": "readback.not_compared"}


Vertices = list[tuple[float, float, float]]
Triangles = list[tuple[int, int, int]]


def _corner(vertices: Vertices, point: Sequence[float]) -> int:
    """The index of a new corner at ``point``, at the six decimals the export writes."""
    x, y, z = (round(each, 6) for each in point)
    vertices.append((x, y, z))
    return len(vertices) - 1


def _centre(vertices: Vertices, triangle: tuple[int, int, int]) -> list[float]:
    return [sum(vertices[each][axis] for each in triangle) / 3 for axis in range(3)]


def _thirds(vertices: Vertices, triangle: tuple[int, int, int]) -> Triangles:
    """``triangle`` split at its centre into three, wound as it is."""
    a, b, c = triangle
    m = _corner(vertices, _centre(vertices, triangle))
    return [(a, b, m), (b, c, m), (c, a, m)]


def _pocketed(vertices: Vertices, triangle: tuple[int, int, int], radius: float, depth: float) -> Triangles:
    """``triangle`` of a flat top, with a pocket ``depth`` deep in a patch about its centre whose corners lie
    ``radius`` from it. The patch's three triangles meet at a corner below it, and six join the patch to the
    triangle's edges, so the mesh stays closed and wound as it was."""
    a, b, c = triangle
    centre = _centre(vertices, triangle)
    far = max(math.dist(vertices[each], centre) for each in triangle)
    p, q, r = (
        _corner(
            vertices,
            [centre[axis] + radius / far * (vertices[each][axis] - centre[axis]) for axis in range(3)],
        )
        for each in triangle
    )
    s = _corner(vertices, (centre[0], centre[1], centre[2] - depth))
    ring = [(a, b, q), (a, q, p), (b, c, r), (b, r, q), (c, a, p), (c, p, r)]
    return [*ring, (p, q, s), (q, r, s), (r, p, s)]


@needs_oracle
def test_a_pocket_in_a_face_the_files_spread_points_miss_fails_and_is_never_a_pass() -> None:
    """The Ø60 mm cylinder's 1.2 mm fillet, whose reference lies past its budget from the torus, so it is measured on
    the B-rep. Both files hold a pocket 0.3 mm deep in a 0.02 mm patch near the centre of the flat top, more than
    twice the 0.136 mm reach, and the bottom split into triangles at every place the points spread over the file
    fall. The pair stays closed, the same in both files, and within every figure. None of the spread points lies on
    the top, the fillet or the side, so the pocket's face is otherwise unsampled. The points sampled at each face find
    the pocket's deepest corner: both files fail on their bodies, and never pass, as the spread points alone let
    them."""
    shape = filleted_cylinder(60.0, 1.2)
    found_vertices, found_triangles = export.tessellate(shape)
    vertices, triangles = list(found_vertices), list(found_triangles)
    top, bottom = (level(z for _, _, z in vertices) for level in (max, min))
    tops = [each for each in triangles if all(vertices[corner][2] == top for corner in each)]
    middle = min(
        tops, key=lambda each: sum(abs(vertices[corner][0]) + abs(vertices[corner][1]) for corner in each)
    )
    bottoms = [each for each in triangles if all(vertices[corner][2] == bottom for corner in each)]
    split = [
        third for each in bottoms for half in _thirds(vertices, each) for third in _thirds(vertices, half)
    ]
    rest = [each for each in triangles if each != middle and each not in bottoms]
    rest += _pocketed(vertices, middle, 0.01, 0.3)
    count = len(rest) + len(split)
    sampled = {int(each) for each in print_shapes._chosen([(0, count)])}
    assert len(sampled) <= len(split)
    placed, others = iter(split), iter(rest + split[len(sampled) :])
    pocketed = [next(placed) if index in sampled else next(others) for index in range(count)]
    stl = export.stl_bytes(vertices, pocketed)
    package = threemf.dumps(vertices, pocketed, name=PN)
    found = print_readback.read_back(PN, stl, package, expected(shape, None))
    assert (found["status"], [each["field"] for each in found["failures"]]) == (
        "fail",
        ["3mf.bodies", "stl.bodies"],
    )


@needs_oracle
def test_a_face_no_triangle_of_the_file_lies_nearest_is_unknown_and_never_a_pass(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """The Ø60 mm cylinder's 1.2 mm fillet, whose reference lies past its budget from the torus, so it is measured on
    the B-rep, with a Ø0.1 mm disc of its flat top a face of its own: the same solid. The files are the plain
    cylinder's, which pass against it. Their triangle over the disc has its centre and its corners millimetres from
    it, so no triangle of the files goes with that face, and no point of the files samples it. A triangle of another
    face's would stand for none, so the readback can't judge the pair: unknown, never a pass."""
    import numpy  # noqa: PLC0415

    plain = filleted_cylinder(60.0, 1.2)
    stl, package, _ = exporter(plain)
    vertices, triangles = (numpy.array(each, dtype=float) for each in export.tessellate(plain))
    corners = vertices[triangles.astype(int)]
    top = float(vertices[:, 2].max())
    tops = corners[(corners[:, :, 2] == top).all(axis=1)]
    largest = tops[
        numpy.argmax(numpy.linalg.norm(numpy.cross(tops[:, 1] - tops[:, 0], tops[:, 2] - tops[:, 0]), axis=1))
    ]
    at = (largest.mean(axis=0) + largest[0]) / 2
    points = numpy.concatenate([corners.mean(axis=1), vertices])
    assert (
        numpy.linalg.norm(points - at, axis=1).min() > 1.0
    )  # every centre and corner is far outside the disc
    disc = BRepAlgoAPI_Fuse(plain, cylinder(0.05, 1.0, (float(at[0]), float(at[1]), top - 1.0))).Shape()
    assert len(glb.sub_shapes(disc, "Face")) == len(glb.sub_shapes(plain, "Face")) + 1
    assert print_readback.read_back(PN, stl, package, expected(plain)) == PASS
    found = print_readback.read_back(PN, stl, package, expected(disc))
    assert found == {**PASS, "status": "unknown", "reason": "readback.not_compared"}


@needs_oracle
def test_a_bore_left_out_where_the_reference_lies_past_its_budget_fails_and_is_never_unknown() -> None:
    """The Ø60 mm cylinder's 1.2 mm fillet, measured on the B-rep, with a Ø2 mm bore, within the volume allowance;
    the files are the cylinder's without it. No triangle of theirs samples the bore's face, but a point of the
    STEP's shell on it lies far from them, so they fail, as a face no point samples would otherwise read unknown."""
    plain = filleted_cylinder(60.0, 1.2)
    bored = BRepAlgoAPI_Cut(plain, cylinder(1.0, 40.0, (10, 0, -10))).Shape()
    vertices, triangles = export.tessellate(plain)
    stl = export.stl_bytes(vertices, triangles)
    package = threemf.dumps(vertices, triangles, name=PN)
    found = print_readback.read_back(PN, stl, package, expected(bored, None))
    assert (found["status"], [each["field"] for each in found["failures"]]) == (
        "fail",
        ["3mf.bodies", "stl.bodies"],
    )


@needs_oracle
def test_a_point_over_a_reference_triangle_past_its_faces_trim_is_never_credited() -> None:
    """The Ø60 mm cylinder's 1.2 mm fillet, measured on the B-rep, with a Ø6 mm bore. The reference's triangles of
    the flat top reach past the bore's rim, over each chord of it, though the top's plane holds them. A point above
    such a triangle, at a place inside the rim, lies within reach of the triangle but beyond it from the STEP's
    shell: from the trimmed top as from every other face. The export's own mesh passes; with a point of the file
    there, the pair can't be credited: unknown, never a pass."""
    import numpy  # noqa: PLC0415

    shape = BRepAlgoAPI_Cut(filleted_cylinder(60.0, 1.2), cylinder(3.0, 40.0, (0, 0, -10))).Shape()
    deflection = glb.deflection_mm(shape)
    (body,) = print_bodies.step_bodies(shape)
    (reference,) = print_shapes.references(shape, deflection)
    assert reference.mesh is not None and reference.exact
    reach = readback.reach_mm(deflection) + 2 * print_bodies.quantum([body])
    found = reference.mesh.points[reference.mesh.triangles]
    top = found[:, :, 2].max()
    rim = (found[:, :, 2] == top) & (abs(numpy.linalg.norm(found[:, :, :2], axis=2) - 3.0) < 1e-6)
    chord = found[rim.sum(axis=1) == 2][0]
    middle = chord[rim[rim.sum(axis=1) == 2][0]].mean(axis=0)
    sag = 3.0 - numpy.linalg.norm(middle[:2])
    inside = sag * 0.9  # how far inside the rim, still over the triangle
    point = middle * numpy.array([(3.0 - inside) / (3.0 - sag)] * 2 + [1.0])
    point[2] = top + (reach + math.sqrt(reach**2 - inside**2)) / 2
    to_shell = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*point.tolist())).Vertex(), shape)
    assert readback.nearest(point[None, :], reference.mesh)[0] < reach < to_shell.Value()
    vertices, triangles = export.tessellate(shape)
    own = numpy.array(vertices, dtype=float)[numpy.array(triangles, dtype=int)]
    assert print_shapes.apart([print_shapes.Pair(body, reference, own)], deflection) is None
    sampled = print_shapes._chosen([(0, len(own) + 1)])
    tiny = point + numpy.array([[0, 0, 0], [1e-6, 0, 0], [0, 1e-6, 0]])
    held = numpy.insert(own, int(sampled[len(sampled) // 2]), tiny, axis=0)
    with pytest.raises(print_shapes.NotCompared):
        print_shapes.apart([print_shapes.Pair(body, reference, held)], deflection)


@needs_oracle
def test_a_reference_the_exports_own_mesh_cant_be_compared_on_is_unknown_and_never_a_pass(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Ø60 mm cylinder's 1.2 mm fillet and its files, unchanged, with ``MAX_WORK`` at what the comparison of a
    file, or of the export's own mesh, takes. With that mesh, the reference is vouched for and the files pass. With
    the mesh's triangles each split into three, the same geometry past the work, the mesh can't be compared, so
    nothing vouches for the reference, and the files read unknown, never a pass."""
    import numpy  # noqa: PLC0415

    shape = filleted_cylinder(60.0, 1.2)
    stl, package, _ = exporter(shape)
    deflection = glb.deflection_mm(shape)
    bodies = print_bodies.step_bodies(shape)
    references = print_shapes.references(shape, deflection)
    vertices, triangles = export.tessellate(shape)
    corners = numpy.zeros((max(len(mesh.read_stl(stl)[1]), len(triangles)), 3, 3))
    monkeypatch.setattr(
        print_shapes, "MAX_WORK", print_shapes._work(print_shapes.Pair(bodies[0], references[0], corners))
    )
    bounds = print_bound.doubts(shape, deflection)
    split = list(vertices)
    thirds = [third for each in triangles for third in _thirds(split, each)]
    for own, status in (
        ((vertices, triangles), PASS),
        ((split, thirds), {**PASS, "status": "unknown", "reason": "readback.not_compared"}),
    ):
        arrays = (numpy.array(own[0], dtype=float), numpy.array(own[1], dtype=int))
        vouched = print_readback.vouched(bodies, references, arrays, deflection, bounds=bounds)
        stated = print_readback.Expected(rotation.rounded(matrix(TURNED)), bodies, vouched, deflection)
        assert print_readback.read_back(PN, stl, package, stated) == status


@needs_oracle
def test_a_part_far_from_the_origin_turned_45_degrees_is_written_and_its_readback_keeps_its_0_001_mm(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """A corner at x = 50,000 mm turned 45° about z lands at x = 35355.35 mm, which a binary STL stores as
    35355.3515625. The export holds the STL to the 3MF by the 32-bit floats the STL can hold, so it writes both
    files; the readback keeps its 0.001 mm between the STL and the placed 3MF, so it fails there and never passes."""
    _, _, result = exporter(box((10.0, 20.0, 30.0), (50_000.0, 0.0, 0.0)), {"axis": [0, 0, 1], "deg": 45})
    assert result["coverage"] == {"status": "pass"}
    assert sorted(each["format"] for each in result["output"]["files"]) == ["3mf", "stl"]
    (found,) = result["output"]["readback"]
    assert found["status"] == "fail"
    assert [each["field"] for each in found["failures"]] == ["stl.bounds", "stl.triangles"]


@needs_oracle
def test_a_part_far_from_the_origin_turned_30_degrees_reads_back_as_a_pass(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """The export turns the corners by the rotation at six decimals, and the readback places the 3MF by the same
    numbers: unrounded, a box near x = 10,000 mm turned 30° about z would be 0.004 mm off."""
    _, _, result = exporter(box((10.0, 20.0, 30.0), (10_000.0, 0.0, 0.0)), {"axis": [0, 0, 1], "deg": 30})
    assert result["output"]["readback"] == [PASS]


@needs_oracle
def test_a_3mf_whose_transform_is_a_little_off_is_held_against_the_stl_as_it_places_the_mesh(
    exporter: Callable[..., tuple[bytes, bytes, dict[str, Any]]],
) -> None:
    """A 4000 mm box exported as modelled, with only the 3MF's x coefficient set to 1.0000005: an entry within 1e-6
    of the rotation, and a 3MF placed about 0.0019 mm wider than the unchanged STL."""
    stl, package, result = exporter(box((4000.0, 20.0, 30.0)), None)
    assert result["output"]["readback"] == [PASS]
    off = _model_edited(
        package,
        lambda text: text.replace(
            '<item objectid="1"/>',
            '<item objectid="1" transform="1.0000005 0 0 0 1 0 0 0 1 0 0 0"/>',
        ),
    )
    found = print_readback.read_back(PN, stl, off, expected(box((4000.0, 20.0, 30.0)), None))
    assert found["status"] == "fail"
    assert "stl.bounds" in {each["field"] for each in found["failures"]}


LIMITED: dict[str, tuple[dict[str, int], list[str]]] = {
    "an STL past the bytes": ({"file_bytes": 600}, ["3mf.read", "stl.read"]),
    "a 3MF past the bytes": ({"file_bytes": 1000}, ["3mf.read"]),
    "a 3MF past what it unpacks to": ({"unpacked_bytes": 1000}, ["3mf.read"]),
    "a 3MF past its entries": ({"entries": 2}, ["3mf.read"]),
    "a 3MF past its build items": ({"build_items": 0}, ["3mf.read"]),
    "a mesh past its triangles": ({"triangles": 11}, ["3mf.read", "stl.read"]),
    "a mesh past its bodies": ({"bodies": 0}, ["3mf.bodies", "stl.bodies"]),
}


@needs_oracle
@pytest.mark.parametrize("case", sorted(LIMITED))
def test_a_file_past_the_readbacks_limits_fails_on_its_field_and_is_not_read_on(
    case: str, turned: tuple[bytes, bytes, dict[str, Any]]
) -> None:
    """The box's STL is 684 bytes, and its 3MF about 2 kB in 3 entries, which unpack to more than 1 kB; the box has
    1 build item, 12 triangles and 1 body."""
    limits, fields = LIMITED[case]
    found = print_readback.read_back(PN, turned[0], turned[1], expected(), print_readback.Limits(**limits))
    assert found["status"] == "fail"
    assert [each["field"] for each in found["failures"]] == fields


@needs_oracle
def test_an_stl_of_another_size_than_its_triangle_count_is_not_read_on(
    turned: tuple[bytes, bytes, dict[str, Any]],
) -> None:
    found = print_readback.read_back(PN, turned[0] + b"\0" * 50, turned[1], expected())
    assert [(each["field"], each["message"]) for each in found["failures"]] == [
        ("stl.read", "the STL is 734 bytes, and a binary STL of 12 triangles is another size")
    ]


@needs_oracle
def test_without_lib3mf_the_readback_is_unknown_with_oracle_missing_and_never_a_pass(
    turned: tuple[bytes, bytes, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host whose lib3mf doesn't import: unknown, as on a host without it."""
    monkeypatch.setitem(sys.modules, "lib3mf", None)
    assert print_readback.read_back(PN, turned[0], turned[1], expected()) == {
        "pn": PN,
        "status": "unknown",
        "failures": [],
        "reason": "readback.oracle_missing",
    }


def hinted() -> Part:
    return Part(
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


def through_host(base: Path, request: dict[str, Any]) -> Any:
    """The reply to ``request`` from the provider the real host starts from its shipped manifest."""
    connection = start_provider(
        load_manifest(MANIFEST), [sys.executable, "-m", "benchhand_kernel"], project_root=base / "project"
    )
    assert not isinstance(connection, ProviderFailure), connection
    try:
        params = {"projectRoot": str(base / "project"), "outDir": str(base / "out"), "input": request}
        found = call_hook([connection], HookRequest("kernel", "export", params)).result(timeout=300)
    finally:
        connection.close()
    assert found.failure is None, found.failure
    assert found.result is not None
    return found


def _rotations() -> list[dict[str, Any] | None]:
    return [
        fdm_readback.export_rotation(each.arguments["orientation"])
        for each in FdmPlugin().outputs(hinted(), None, None, {})
    ]


@needs_oracle
def test_a_hinted_fdm_part_exports_through_the_real_host_and_its_print_readback_passes(
    tmp_path: Path,
) -> None:
    """M3.6's hinted orientation becomes the export's rotation; the real host starts the provider from its shipped
    manifest, checks the files it lists as it copies them, and the readback the provider sends back makes
    ``fdm.print_readback`` pass."""
    rotations = _rotations()
    assert rotations == [{"axis": [1.0, 0.0, 0.0], "deg": 90.0}] * 2  # the 3MF's and the STL's
    found = through_host(tmp_path, prepared(tmp_path, {"pn": PN, "rotation": rotations[0]}))
    assert found.coverage == "pass"
    output = KernelExportOutput.model_validate(found.result["output"])
    assert sorted((each.name, each.role) for each in found.artifacts) == [
        ("exports/TST-0001.3mf", "export-3mf"),
        ("exports/TST-0001.stl", "export-stl"),
    ]
    package = next(each.data for each in found.artifacts if each.role == "export-3mf")
    assert [each.transform for each in threemf.read(package).build] == [TURNED_TRANSFORM]
    result = fdm_readback.print_readback(PN, output.readback)
    assert (result.check, result.status.value, result.reason) == ("fdm.print_readback", "pass", None)


@pytest.mark.parametrize("fmt", ["stl", "3mf"])
def test_a_part_exported_in_one_format_through_the_real_host_earns_no_print_readback(
    fmt: str, tmp_path: Path
) -> None:
    """The export still holds the two files against each other, but only the one asked for is written, so no
    readback is sent and ``fdm.print_readback`` is unknown."""
    found = through_host(tmp_path, prepared(tmp_path, {"pn": PN, "rotation": TURNED}, formats=(fmt,)))
    assert [(each.name, each.role) for each in found.artifacts] == [
        (f"exports/TST-0001.{fmt}", f"export-{fmt}")
    ]
    output = KernelExportOutput.model_validate(found.result["output"])
    assert output.readback == []
    result = fdm_readback.print_readback(PN, output.readback)
    assert (result.status.value, result.reason) == ("unknown", "readback.missing")


@pytest.mark.skipif(not LINUX_ARM64, reason="Linux arm64 only: build123d installs py-lib3mf there")
def test_on_linux_arm64_the_export_writes_both_files_and_the_readback_is_unknown(tmp_path: Path) -> None:
    """build123d's ``py-lib3mf`` gives a ``lib3mf`` module with another interface on Linux arm64; the readback is
    unknown there, and the files are still written. Nothing is hidden: the locked environment as it is."""
    assert (
        importlib.util.find_spec("lib3mf") is not None
    )  # py-lib3mf's module, which the readback must not use
    found = through_host(tmp_path, prepared(tmp_path, {"pn": PN, "rotation": TURNED}))
    assert sorted(each.name for each in found.artifacts) == ["exports/TST-0001.3mf", "exports/TST-0001.stl"]
    assert found.result["output"]["readback"] == [
        {"pn": PN, "status": "unknown", "failures": [], "reason": "readback.oracle_missing"}
    ]
