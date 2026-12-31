# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""LMP-0004, the lamp's CadQuery head housing, built by kernel-cadquery for the build123d suite's print readback
(bhn-iradr).

kernel-build123d reads the lamp's print files back, and no environment holds both kernels, so the build123d suite
reads the committed STEPs under ``fixtures/lamp-fdm-cq/``: the fixture's 2.4 mm shade wall, and the 3.0 mm the rc9
smoke's build C sets (bhn-l0vrv). ``test_lmp_0004_builds_to_the_committed_step`` holds each to a fresh build, and
``BENCHHAND_WRITE_FIXTURE=1`` writes them again from it. The build takes a few seconds, so it runs in
the kernel suites (``provider-conformance``), not on a pull request.

The two are compared by their geometry, not their bytes: a build on another host (w1, x86_64) moves the B-spline
shade's coordinates by about 1e-11 mm (byte 5377 of the file), which no one sees in the part and every hash sees
(bhn-5kg64). The fixtures stay as committed; no host writes its own."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from benchhand_kernel import adapters, measure, step
from provider_driver import provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "cadquery":
    pytest.skip(
        "LMP-0004 is a CadQuery part; the build123d suite reads it back in test_print_readback.py",
        allow_module_level=True,
    )

PART = CHECKOUT / "tests" / "fixtures" / "lamp-fdm" / "parts" / "LMP-0004"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm-cq"
REL_TOLERANCE = 1e-6
"""The relative tolerance of the volume and inertia. A host's rounding moves them by about 1e-11; a change of
0.001 mm to a wall or a hole moves the volume by about 1e-4, so a real change is a hundred times past it."""
ABS_TOLERANCE_MM = 1e-6
"""The absolute tolerance of the bounds and the centre of mass, in mm: a thousand times the rounding of a host and
a thousandth of the least change that is a change of the part."""


def geometry(path: Path) -> dict[str, Any]:
    """What the STEP at ``path`` holds: whether it is valid, its solids and faces, and its volume, centre of mass,
    inertia and bounds read back through OCCT. ``StepError`` when it doesn't read, or holds other than one shape."""
    shape = step.read_shape(path)[1]
    mass = measure.mass_of(shape)
    low, high = measure.bounds_of(shape)
    return {
        "valid": measure.is_valid(shape),
        "solids": measure.count_solids(shape),
        "faces": measure.count_faces(shape),
        "volume_mm3": mass.volume_mm3,
        "centre_mm": mass.centre_mm,
        "inertia_mm5": mass.inertia_mm5,
        "bounds_mm": (*low, *high),
    }


def within_tolerance(want: dict[str, Any]) -> dict[str, Any]:
    """``want`` with its measures as ``pytest.approx`` of the tolerances above, the counts and the validity exact."""
    inertia_floor = REL_TOLERANCE * abs(want["volume_mm3"])
    return {
        **want,
        "volume_mm3": pytest.approx(want["volume_mm3"], rel=REL_TOLERANCE),
        "centre_mm": pytest.approx(want["centre_mm"], abs=ABS_TOLERANCE_MM),
        "inertia_mm5": pytest.approx(want["inertia_mm5"], rel=REL_TOLERANCE, abs=inertia_floor),
        "bounds_mm": pytest.approx(want["bounds_mm"], abs=ABS_TOLERANCE_MM),
    }


@pytest.mark.parametrize(
    ("wall", "name"), [(None, "LMP-0004.step"), (3.0, "LMP-0004-wall-3.0.step")], ids=["fixture", "wall-3.0"]
)
def test_lmp_0004_builds_to_the_committed_step(tmp_path: Path, wall: float | None, name: str) -> None:
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (PART / "model.py").read_text(encoding="utf-8")
    parameters = tomllib.loads((PART / "part.toml").read_text(encoding="utf-8"))["parameters"]
    if wall is not None:
        parameters["shade_wall"] = wall
    with provider(project, scratch) as host:
        request = {**part(project, out, "LMP-0004", source), "parameters": parameters}
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("LMP-0004", "pass")]
    built_step = out / "parts" / "LMP-0004" / "part.step"
    if os.environ.get("BENCHHAND_WRITE_FIXTURE") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        (FIXTURES / name).write_bytes(built_step.read_bytes())
    assert geometry(built_step) == within_tolerance(geometry(FIXTURES / name))
