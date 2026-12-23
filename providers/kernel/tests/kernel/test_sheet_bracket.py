# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``sheet-bracket`` fixture's geometry, built by CadQuery (design-v8.7 §14 M3.23; bead bhn-ni4ib.24).

`task kernel-test -- cadquery providers/kernel/tests/kernel/test_sheet_bracket.py` loads ``BRK-0001/model.py`` with its
``part.toml`` parameters through the kernel adapter and reads the solid back: two 90 degree bends of 2 mm inside and
4 mm outside, a 2 mm wall, a ⌀6 through-hole in the base and a relief at each of the four bend ends. The sheet plugin
that unfolds it is M3.25. The model is CadQuery's, so the build123d suite skips the module."""

from __future__ import annotations

import math
import os
import tomllib
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "cadquery", reason="BRK-0001's model.py is a CadQuery model"
)

PART = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "sheet-bracket" / "parts" / "BRK-0001"
PARAMS = tomllib.loads((PART / "part.toml").read_text(encoding="utf-8"))["parameters"]
T, R = PARAMS["thickness"], PARAMS["inner_radius"]
WIDTH, DEPTH, RISE = PARAMS["base_width"], PARAMS["depth"], PARAMS["flange_height"]
RELIEF = PARAMS["relief_width"]
CENTRE = R + T
"""Each bend's centre sits this far from the outer faces, in x from its flange and in z from the base."""
MID = DEPTH / 2


@pytest.fixture(scope="module")
def bracket() -> Any:
    from benchhand_kernel.adapters.cadquery import load_shape

    return load_shape(PART / "model.py", PARAMS)


def _inside(shape: Any, x: float, y: float, z: float) -> bool:
    import cadquery as cq

    return bool(shape.isInside(cq.Vector(x, y, z), 1e-6))


def _cylinders(shape: Any) -> list[tuple[float, str, float]]:
    """Each cylindrical face as its radius, its axis (x, y or z) and the angle it sweeps in degrees, from its area
    over the radius and the length along its axis."""
    found = []
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue
        cylinder = face._geomAdaptor().Cylinder()  # noqa: SLF001 - OCCT's surface, which CadQuery doesn't wrap
        direction = cylinder.Axis().Direction()
        axis = "xyz"[max(range(3), key=lambda i: abs((direction.X(), direction.Y(), direction.Z())[i]))]
        box = face.BoundingBox()
        length = {"x": box.xlen, "y": box.ylen, "z": box.zlen}[axis]
        radius = cylinder.Radius()
        found.append((round(radius, 6), axis, round(math.degrees(face.Area() / (radius * length)), 3)))
    return sorted(found)


def test_the_bracket_has_two_90_degree_bends_of_2_mm_inside_and_4_mm_outside_and_a_6_mm_hole(
    bracket: Any,
) -> None:
    box = bracket.BoundingBox()

    assert (box.xmin, box.ymin, box.zmin) == pytest.approx((0, 0, 0), abs=1e-6)
    assert (box.xmax, box.ymax, box.zmax) == pytest.approx((WIDTH, DEPTH, RISE), abs=1e-6)
    assert _cylinders(bracket) == [
        (2.0, "y", 90.0),
        (2.0, "y", 90.0),
        (3.0, "z", 360.0),
        (4.0, "y", 90.0),
        (4.0, "y", 90.0),
    ]


SECTION = {
    "the left flange's wall": ((T / 2, RISE - 1), True),
    "past the left flange's inner face": ((T + 0.1, RISE - 1), False),
    "the right flange's wall": ((WIDTH - T / 2, RISE - 1), True),
    "past the right flange's inner face": ((WIDTH - T - 0.1, RISE - 1), False),
    "the base's wall": ((10, T / 2), True),
    "over the base": ((10, T + 0.1), False),
    "the left bend's wall": (
        (CENTRE - (R + T / 2) / math.sqrt(2), CENTRE - (R + T / 2) / math.sqrt(2)),
        True,
    ),
    "inside the left bend's inner radius": (
        (CENTRE - (R - 0.1) / math.sqrt(2), CENTRE - (R - 0.1) / math.sqrt(2)),
        False,
    ),
    "outside the left bend's outer radius": (
        (CENTRE - (R + T + 0.1) / math.sqrt(2), CENTRE - (R + T + 0.1) / math.sqrt(2)),
        False,
    ),
    "the right bend's wall": (
        (WIDTH - CENTRE + (R + T / 2) / math.sqrt(2), CENTRE - (R + T / 2) / math.sqrt(2)),
        True,
    ),
    "the hole": ((WIDTH / 2 + 2.9, T / 2), False),
    "the base beside the hole": ((WIDTH / 2 + 3.1, T / 2), True),
}


@pytest.mark.parametrize(("point", "solid"), SECTION.values(), ids=SECTION.keys())
def test_a_section_clear_of_the_reliefs_is_a_2_mm_wall_round_the_bends_and_through_the_hole(
    bracket: Any, point: tuple[float, float], solid: bool
) -> None:
    assert _inside(bracket, point[0], MID, point[1]) is solid


BEND_ENDS = {
    "left bend, front": (CENTRE, RELIEF / 2),
    "left bend, back": (CENTRE, DEPTH - RELIEF / 2),
    "right bend, front": (WIDTH - CENTRE, RELIEF / 2),
    "right bend, back": (WIDTH - CENTRE, DEPTH - RELIEF / 2),
}


@pytest.mark.parametrize(("centre", "y"), BEND_ENDS.values(), ids=BEND_ENDS.keys())
def test_each_bend_end_has_a_relief_that_runs_into_the_base_past_the_tangent_line(
    bracket: Any, centre: float, y: float
) -> None:
    side = -1 if centre < WIDTH / 2 else 1
    wall = (R + T / 2) / math.sqrt(2)
    flange = centre + side * (CENTRE - T / 2)
    into_base = centre - side * RELIEF / 2
    past_relief = centre - side * (RELIEF + 0.5)

    assert not _inside(bracket, centre + side * wall, y, CENTRE - wall)  # the bend
    assert not _inside(bracket, flange, y, RISE - 1)  # the flange
    assert not _inside(bracket, into_base, y, T / 2)  # the base, up to relief_width past the tangent line
    assert _inside(bracket, past_relief, y, T / 2)  # the base beyond the relief
    assert _inside(bracket, centre + side * wall, MID, CENTRE - wall)  # the bend, clear of the relief
