# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Parts with a modelled thread: the threaded rod and the 68 mm tapped block of ``tests/fixtures/threaded-fdm``
(beads bhn-zoiar, bhn-36kjh), as STEP files in ``providers/kernel/tests/fixtures/threaded-fdm-bd``. Each thread is one
long helical B-spline face.

The print files of each read back as a pass: the STEP's shell is measured to the volume its mesh converges to, where
OCCT's default integration missed a long helical face's volume by 0.4 %, so the readback failed a correct file;
``mass_props`` gives that volume too. The rod in its block only touches it, and the overlap Boolean finds that within
the kernel deadline. The reference mesh meshes a free-form face's interior at the export's deflection, not half of it, and still lies within its
budget of the surface, with every other face meshed as before. That reference sags farther from a free-form surface,
so a dent that a finer one shows beyond reach can lie within reach of it: on a free-form patch, neither the GLB's
agreement nor the print files' comparison credits such a dent. Each case runs in the provider's environment (``task
kernel-test -- build123d``); the readback's oracles are in the build123d lock only."""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy
import pytest
from benchhand_kernel import (
    export,
    glb,
    measure,
    print_bodies,
    print_bound,
    print_readback,
    print_shapes,
    readback,
    step,
)
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
from OCP.BRepGProp import BRepGProp
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance
from provider_driver import provider
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "providers" / "kernel" / "tests" / "fixtures" / "threaded-fdm-bd"
ROD, TAPPED = "TAP-0001", "TAP-0002"
ORACLES = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="lib3mf and trimesh are in the build123d lock only",
)


def shape_of(pn: str) -> Any:
    return step.read_shape(FIXTURES / f"{pn}.step")[1]


def exported(base: Path, pn: str) -> dict[str, Any]:
    """The ``kernel/export`` result of the fixture ``pn``'s STL and 3MF, through the provider."""
    snapshot, out = base / "snapshot", base / "out"
    for folder in (base / "project", snapshot, base / "tmp", out / "exports"):
        folder.mkdir(parents=True)
    path = snapshot / f"{pn}.step"
    path.write_bytes((FIXTURES / f"{pn}.step").read_bytes())
    (snapshot / f"{pn}.glb").write_bytes(b"glTF")
    request = {
        "geometry": [
            {
                "pn": pn,
                "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                "glb": {"path": str(snapshot / f"{pn}.glb"), "sha256": hashlib.sha256(b"glTF").hexdigest()},
                "source": "built",
            }
        ],
        "parts": [{"pn": pn}],
        "formats": ["stl", "3mf"],
        "outputs": [
            {"pn": pn, "format": fmt, "path": str(out / "exports" / f"{pn}.{fmt}")} for fmt in ("stl", "3mf")
        ],
    }
    with provider(base, base / "tmp") as host:
        return host.export(out, request).result


@ORACLES
@pytest.mark.parametrize("pn", [ROD, TAPPED])
def test_a_modelled_thread_s_print_files_read_back_as_a_pass(tmp_path: Path, pn: str) -> None:
    result = exported(tmp_path, pn)
    assert result["coverage"] == {"status": "pass"}
    assert result["output"]["readback"] == [{"pn": pn, "status": "pass", "failures": []}]


@pytest.mark.parametrize("pn", [ROD, TAPPED])
def test_a_helical_shell_s_volume_is_the_one_its_mesh_converges_to(pn: str) -> None:
    """The volume the readback holds a file to is the exact one, to OCCT's adaptive integration at 1e-9, and the
    export's own mesh lies within the readback's tolerance of it. OCCT's default rule gave the tap 58,952.6 mm3."""
    shape = shape_of(pn)
    exact = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, exact, 1e-9)
    (body,) = print_bodies.step_bodies(shape)
    assert body.volume_mm3 == pytest.approx(exact.Mass(), rel=1e-5)
    assert measure.mass_of(shape).volume_mm3 == pytest.approx(exact.Mass(), rel=1e-5), (
        "mass_props (bhn-skv2p)"
    )
    vertices, triangles = export.tessellate(shape)
    meshed = print_bodies.signed_volume(numpy.array(vertices), numpy.array(triangles))
    tolerance = print_bodies.whole_tolerance((body,), glb.deflection_mm(shape))
    assert abs(meshed - body.volume_mm3) <= tolerance


def _tolerance(shape: Any) -> float:
    """The largest tolerance of a vertex of ``shape``."""
    return ShapeAnalysis_ShapeTolerance().Tolerance(shape, 1)


def test_the_rod_in_its_tapped_block_only_touches_and_the_check_leaves_them_as_they_were() -> None:
    """The rod's thread lies on the tap's, so the two only touch: no overlap. OCCT's exact Boolean took 443 s to
    find that, past the 300 s kernel deadline; the fuzzy one ``measure.overlap`` takes is 24 s (bead bhn-7i2ds). The
    fuzzy Boolean would grow each argument's tolerances in place, and a provider overlaps a part it holds with the
    next: each comes out as it went in."""
    rod, block = shape_of(ROD), shape_of(TAPPED)
    before = _tolerance(rod), _tolerance(block)
    assert measure.overlap(rod, block).components == []
    assert (_tolerance(rod), _tolerance(block)) == before


def _triangulations(copy: Any) -> list[tuple[str, int]]:
    """Each face's surface kind and triangle count."""
    return [
        (BRepAdaptor_Surface(face).GetType().name.removeprefix("GeomAbs_"), len(glb.face_triangles(face)[1]))
        for face in glb.sub_shapes(copy, "Face")
    ]


def test_a_reference_meshes_a_helical_face_coarser_inside_and_stays_within_its_budget() -> None:
    """The reference of the rod holds its helical face's interior to the export's deflection ``d``, not ``d / 2``:
    fewer triangles on that face, the same on every analytic face, and within ``BUDGET_FACTOR * d`` of every
    free-form surface, so no face of the reference is measured on the B-rep instead."""
    shape = shape_of(ROD)
    deflection = glb.deflection_mm(shape)
    linear = readback.REFERENCE_FACTOR * deflection
    plain = BRepBuilderAPI_Copy(shape, True).Shape()
    glb.mesh_shape(plain, linear)
    copy, reference = readback.remeshed(shape, linear)
    coarse, fine = _triangulations(copy), _triangulations(plain)
    free = [number for number, (kind, _) in enumerate(fine) if kind in glb.FREE_FORM]
    assert free, "the rod's thread is a free-form face"
    assert all(coarse[number][1] < fine[number][1] for number in free)
    assert [each for number, each in enumerate(coarse) if number not in free] == [
        each for number, each in enumerate(fine) if number not in free
    ]
    budget = readback.BUDGET_FACTOR * deflection
    measured = readback.face_deviations(copy, reference)
    assert measured and all(away <= budget for away, _, _ in measured)


def _bulge() -> Any:
    """A 60 mm tall solid through circles of 30, 45 and 30 mm radius: one smooth B-spline side, bulging outward, and
    two flat ends. Its deflection is the 0.05 mm cap, so its reach is 0.155 mm."""
    loft = BRepOffsetAPI_ThruSections(True, False)
    for z, radius in ((0.0, 30.0), (30.0, 45.0), (60.0, 30.0)):
        circle = gp_Circ(gp_Ax2(gp_Pnt(0.0, 0.0, z), gp_Dir(0.0, 0.0, 1.0)), radius)
        loft.AddWire(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire())
    loft.Build()
    return loft.Shape()


@contextlib.contextmanager
def _fine_reference() -> Iterator[None]:
    """``readback`` with a free-form face's interior meshed at the reference's own deflection, as before bhn-zoiar."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(readback, "FREE_FORM_INTERIOR_FACTOR", 1.0)
        yield


def _dent(shape: Any, points: Any, reach: float) -> tuple[int, Any]:
    """Which of ``points``, near the side of ``shape``, to move and where: along the side's inward normal from its
    foot, to halfway between the reach of the reference mesh and that of the finer one, at the point where the two
    differ most. The first lies nearer it, as it sags farther inward."""
    face = next(
        each for each in glb.sub_shapes(shape, "Face") if readback._surface_name(each) in glb.FREE_FORM
    )
    surface = BRep_Tool.Surface_s(face)
    linear = readback.REFERENCE_FACTOR * glb.deflection_mm(shape)
    _, coarse = readback.remeshed(shape, linear)
    with _fine_reference():
        _, fine = readback.remeshed(shape, linear)
    feet, inward = [], []
    for point in points:
        projection = GeomAPI_ProjectPointOnSurf(gp_Pnt(*[float(each) for each in point]), surface)
        normal = GeomLProp_SLProps(surface, *projection.LowerDistanceParameters(), 1, 1e-9).Normal()
        foot = projection.NearestPoint()
        feet.append([foot.X(), foot.Y(), foot.Z()])
        inward.append([normal.X(), normal.Y(), normal.Z()])
    feet, inward = numpy.array(feet), numpy.array(inward)
    inward *= -numpy.sign((inward[:, :2] * feet[:, :2]).sum(axis=1))[:, None]
    sags = readback.nearest(feet, coarse), readback.nearest(feet, fine)
    side = (feet[:, 2] > 1.0) & (feet[:, 2] < 59.0)
    index = int(numpy.argmax(numpy.where(side, sags[0] - sags[1], -numpy.inf)))
    dented = feet[index] + (reach + (sags[0][index] + sags[1][index]) / 2) * inward[index]
    assert readback.nearest(dented[None, :], coarse)[0] <= reach < readback.nearest(dented[None, :], fine)[0]
    return index, dented


def test_a_dent_within_reach_of_the_coarser_reference_only_doesnt_agree() -> None:
    """The bulge's GLB with one sampled corner of its side moved inward to where the reference lies within reach
    but the finer reference doesn't. The finer reference disagrees; this one can't credit the dent either, as the
    point lies beyond reach of the B-rep: unknown, never a pass."""
    shape = _bulge()
    data = glb.part_glb(shape, glb.deflection_mm(shape))[0]
    document, binary = glb.unpack(data)
    mesh = glb.read_face_mesh(document, binary)
    samples, _ = readback._samples(mesh)
    corners = [numpy.flatnonzero((mesh.points == each).all(axis=1)) for each in samples]
    sampled = [(found[0], each) for found, each in zip(corners, samples, strict=True) if len(found)]
    index, dented = _dent(
        shape, numpy.array([each for _, each in sampled]), readback.reach_mm(mesh.deflection_mm)
    )
    node = next(each for each in document["nodes"] if each.get("name") == glb.FACES)
    accessor = document["accessors"][
        document["meshes"][node["mesh"]]["primitives"][0]["attributes"]["POSITION"]
    ]
    start = document["bufferViews"][accessor["bufferView"]].get("byteOffset", 0) + accessor.get(
        "byteOffset", 0
    )
    edited = bytearray(binary)
    positions = numpy.frombuffer(edited, dtype="<f4", count=3 * accessor["count"], offset=start).reshape(
        -1, 3
    )
    vertex = int(sampled[index][0])
    assert vertex < len(positions), "the moved corner is on the first primitive, the side"
    positions[vertex] = numpy.array([dented[0], dented[2], -dented[1]]) / 1000.0
    moved = glb.pack(document, bytes(edited))

    with _fine_reference():
        assert readback.agreement(shape, moved).status == "disagree"
    assert readback.agreement(shape, data).status == "agree"
    verdict = readback.agreement(shape, moved)
    assert verdict.status == "unknown"
    assert "only by the reference mesh's own error" in verdict.reason


@ORACLES
def test_a_dent_within_reach_of_the_coarser_reference_only_is_never_credited_to_a_print_file() -> None:
    """The bulge's print mesh, its own export mesh with one sampled triangle of its side moved inward the same way,
    so the shell's volume, centre and bounds still pair and the unmodified mesh vouches for the reference. The finer
    reference fails it; this one can't credit it: ``NotCompared``, never a pass."""
    shape = _bulge()
    deflection = glb.deflection_mm(shape)
    (body,) = print_bodies.step_bodies(shape)
    vertices, triangles = (numpy.array(each) for each in export.tessellate(shape))
    vertices = vertices.astype(float)
    own = (vertices, triangles)
    bounds = print_bound.doubts(shape, deflection)
    chosen = print_shapes._chosen([(0, len(triangles))])
    centres = vertices[triangles[chosen]].mean(axis=1)
    reach = readback.reach_mm(deflection) + 2 * print_bodies.quantum([body])
    index, dented = _dent(shape, centres, reach)
    moved = vertices.copy()
    moved[triangles[chosen[index]]] += dented - centres[index]
    pieces = print_bodies.mesh_bodies(moved, triangles, 1)
    assert not isinstance(pieces, int)
    assert print_bodies.pair_up([body], pieces.bodies, deflection)[0] is None
    held = moved[triangles]

    with _fine_reference():
        (fine,) = print_readback.vouched(
            [body], print_shapes.references(shape, deflection), own, deflection, bounds=bounds
        )
    assert fine.doubt is None
    assert print_shapes.apart([print_shapes.Pair(body, fine, held)], deflection) is not None
    (reference,) = print_readback.vouched(
        [body], print_shapes.references(shape, deflection), own, deflection, bounds=bounds
    )
    assert (reference.doubt, reference.exact) == (None, ())
    assert print_shapes.apart([print_shapes.Pair(body, reference, vertices[triangles])], deflection) is None
    with pytest.raises(print_shapes.NotCompared, match="only by the reference mesh's own error"):
        print_shapes.apart([print_shapes.Pair(body, reference, held)], deflection)
