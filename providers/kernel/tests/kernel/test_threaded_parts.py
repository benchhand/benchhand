# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Parts with a modelled thread: the threaded rod and the 68 mm tapped block of ``tests/fixtures/threaded-fdm``
(beads bhn-zoiar, bhn-36kjh), as STEP files in ``providers/kernel/tests/fixtures/threaded-fdm-bd``. Each thread is one
long helical B-spline face.

The print files of each read back as a pass: the STEP's shell is measured to the volume its mesh converges to, where
OCCT's default integration missed a long helical face's volume by 0.4 %, so the readback failed a correct file. The
reference mesh meshes a free-form face's interior at the export's deflection, not half of it, and still lies within its
budget of the surface, with every other face meshed as before. Each case runs in the provider's environment (``task
kernel-test -- build123d``); the readback's oracles are in the build123d lock only."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import numpy
import pytest
from benchhand_kernel import export, glb, print_bodies, print_shapes, readback, step
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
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
    vertices, triangles = export.tessellate(shape)
    meshed = print_bodies.signed_volume(numpy.array(vertices), numpy.array(triangles))
    tolerance = print_bodies.whole_tolerance((body,), glb.deflection_mm(shape))
    assert abs(meshed - body.volume_mm3) <= tolerance


def _triangulations(copy: Any) -> list[tuple[str, int]]:
    """Each face's surface kind and triangle count."""
    return [
        (BRepAdaptor_Surface(face).GetType().name.removeprefix("GeomAbs_"), len(glb.face_triangles(face)[1]))
        for face in glb.sub_shapes(copy, "Face")
    ]


def test_a_reference_meshes_a_helical_face_coarser_inside_and_stays_within_its_budget() -> None:
    """The reference of the rod holds its helical face's interior to the export's deflection ``d``, not ``d / 2``:
    fewer triangles on that face, the same on every analytic face, and within ``BUDGET_FACTOR * d`` of every
    free-form surface, so the reference needs no exact face and vouches for the export."""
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
    (found,) = print_shapes.references(shape, deflection)
    assert (found.doubt, found.exact) == (None, ())
