# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The von Mises render (M6.8a): the grid it draws, its refusals, and the PNG it writes.

PyVista and VTK are the provider's dependencies (bhn-7np5b). Where ``CI`` is set, a missing
VTK or EGL backend FAILS the file, so the heavy runs can't drop the determinism figure without a word. Anywhere else
the file skips, with the reason. The PNG cases import VTK and draw once, a second or more: they run in the heavy
tier's provider job and the macOS job, never in a pull request's quick tier (the provider's tests aren't in it)."""

from __future__ import annotations

import math
import os
import struct
import tempfile
from functools import cache
from pathlib import Path

import pytest
from benchhand_solver_calculix import render as render_module
from benchhand_solver_calculix.msh import Block, Msh
from benchhand_solver_calculix.render import (
    SIZE,
    RenderError,
    Says,
    deformed_grid,
    render,
    render_captioned,
    text_chunk,
    warp_scale,
)
from benchhand_solver_calculix.results import Fields, Increment

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
AT = Increment(step=1, increment=1, time=1.0)
CORNERS = {1: (0.0, 0.0, 0.0), 2: (10.0, 0.0, 0.0), 3: (0.0, 10.0, 0.0), 4: (0.0, 0.0, 10.0)}
"""One tetrahedron 10 mm along each axis from its corner at the origin."""
MIDSIDE = {
    5: (5.0, 0.0, 0.0),  # corners 1-2
    6: (5.0, 5.0, 0.0),  # 2-3
    7: (0.0, 5.0, 0.0),  # 3-1
    8: (0.0, 0.0, 5.0),  # 1-4
    9: (0.0, 5.0, 5.0),  # 3-4
    10: (5.0, 0.0, 5.0),  # 2-4
}
"""The mid-side nodes of a second-order tetrahedron on those corners, in gmsh's order: 4's last two are 3-4 and 2-4."""
ZERO_STRESS = (0.0,) * 6


@cache
def backend_problem() -> str | None:
    """Why VTK can't draw here, or ``None`` when it can: one tiny render through the module's own path, which needs
    PyVista, VTK and (headless) EGL together."""
    try:
        import pyvista  # noqa: F401, PLC0415 - the provider's dependency, probed here
        import vtk  # noqa: F401, PLC0415 - the provider's dependency, probed here
    except ImportError as error:
        return f"PyVista or VTK can't be imported: {error}"
    mesh = tetrahedron()
    with tempfile.TemporaryDirectory() as folder:
        try:
            render(mesh, fields(mesh), Path(folder) / "probe.png", size=(32, 32))
        except RenderError as error:
            return str(error)
    return None


@pytest.fixture(autouse=True)
def _backend() -> None:
    """Fail where ``CI`` is set and the backend is missing; skip, with the reason, where it isn't."""
    problem = backend_problem()
    if problem is None:
        return
    message = f"the VTK/EGL render backend is missing: {problem}"
    if os.environ.get("CI"):
        pytest.fail(message, pytrace=False)
    pytest.skip(message)


def tetrahedron() -> Msh:
    return Msh(dict(CORNERS), (Block(dim=3, entity=1, kind=4, rows=((1, 1, 2, 3, 4),)),))


def quadratic_tetrahedron() -> Msh:
    row = (1, *range(1, 11))
    return Msh({**CORNERS, **MIDSIDE}, (Block(dim=3, entity=1, kind=11, rows=(row,)),))


def fields(
    mesh: Msh,
    displacement: tuple[float, float, float] = (0.0, 0.0, 0.0),
    stress: tuple[float, ...] = ZERO_STRESS,
) -> Fields:
    return Fields({tag: displacement for tag in mesh.nodes}, {tag: stress for tag in mesh.nodes}, AT)


def test_the_grid_holds_the_mesh_moved_by_the_scaled_displacement() -> None:
    mesh = tetrahedron()
    given = fields(mesh, displacement=(0.0, 0.0, -0.5))
    grid = deformed_grid(mesh, given, scale=4.0)
    assert grid.n_cells == 1
    assert grid.celltypes.tolist() == [10]
    assert grid.points.tolist() == [[0.0, 0.0, -2.0], [10.0, 0.0, -2.0], [0.0, 10.0, -2.0], [0.0, 0.0, 8.0]]


def test_the_grid_carries_the_von_mises_stress_of_each_node() -> None:
    mesh = tetrahedron()
    stresses = {
        1: (100.0, 0, 0, 0, 0, 0),
        2: (0, 0, 0, 10.0, 0, 0),
        3: ZERO_STRESS,
        4: (50.0, 50.0, 50.0, 0, 0, 0),
    }
    grid = deformed_grid(mesh, Fields({tag: (0.0, 0.0, 0.0) for tag in mesh.nodes}, stresses, AT), scale=1.0)
    assert grid.point_data["von Mises"].tolist() == pytest.approx([100.0, 10.0 * math.sqrt(3), 0.0, 0.0])


def test_a_quadratic_tetrahedron_keeps_its_mid_side_nodes_in_vtks_order() -> None:
    mesh = quadratic_tetrahedron()
    grid = deformed_grid(mesh, fields(mesh), scale=1.0)
    assert grid.celltypes.tolist() == [24]
    points = grid.get_cell(0).points.tolist()
    # gmsh lists the edges 3-4 then 2-4 last (nodes 9 and 10); VTK lists 2-4 then 3-4, so the two swap.
    assert points[8] == [5.0, 0.0, 5.0]
    assert points[9] == [0.0, 5.0, 5.0]


def test_the_largest_displacement_is_drawn_as_a_tenth_of_the_bounding_diagonal() -> None:
    mesh = tetrahedron()
    given = fields(mesh, displacement=(0.0, 3.0, 4.0))
    assert warp_scale(mesh, given) == pytest.approx(0.1 * math.sqrt(300.0) / 5.0)


def test_a_part_that_did_not_move_is_drawn_at_scale_one() -> None:
    mesh = tetrahedron()
    assert warp_scale(mesh, fields(mesh)) == 1.0


def test_a_mesh_without_a_volume_element_is_refused() -> None:
    surface = Msh(dict(CORNERS), (Block(dim=2, entity=1, kind=2, rows=((1, 1, 2, 3),)),))
    with pytest.raises(RenderError, match="no tetrahedron"):
        deformed_grid(surface, fields(surface), scale=1.0)


def test_a_node_without_a_displacement_is_refused() -> None:
    mesh = tetrahedron()
    given = fields(mesh)
    del given.displacement[3]
    with pytest.raises(RenderError, match="displacement of node 3 is missing"):
        deformed_grid(mesh, given, scale=1.0)


def test_a_stress_that_is_not_a_number_is_refused() -> None:
    mesh = tetrahedron()
    given = fields(mesh)
    given.stress[2] = (math.nan, 0.0, 0.0, 0.0, 0.0, 0.0)
    with pytest.raises(RenderError, match="stress of node 2 isn't a finite number"):
        deformed_grid(mesh, given, scale=1.0)


def _render(mesh: Msh, folder: Path, name: str) -> bytes:
    out = folder / name
    render(mesh, fields(mesh, displacement=(0.0, 0.0, -1.0), stress=(30.0, 0, 0, 5.0, 0, 0)), out)
    return out.read_bytes()


def test_the_render_writes_a_png_of_the_set_size(tmp_path: Path) -> None:
    body = _render(tetrahedron(), tmp_path, "one.png")
    assert body.startswith(PNG_SIGNATURE)
    assert struct.unpack(">II", body[16:24]) == SIZE


def test_two_renders_of_the_same_results_write_the_same_bytes(tmp_path: Path) -> None:
    mesh = quadratic_tetrahedron()
    assert _render(mesh, tmp_path, "a.png") == _render(mesh, tmp_path, "b.png")


def test_two_captioned_renders_write_the_same_bytes_with_the_lines_in_the_text_chunk(tmp_path: Path) -> None:
    mesh = tetrahedron()
    says = Says(2, False, "a label")
    first, second = tmp_path / "a.png", tmp_path / "b.png"

    drawn = render_captioned(mesh, fields(mesh), first, says)
    render_captioned(mesh, fields(mesh), second, says)

    assert first.read_bytes() == second.read_bytes()
    assert drawn.lines == ("mesh level 2", "not converged", "displacement scale x1", "a label")
    assert text_chunk(drawn.lines) in first.read_bytes()
    assert first.read_bytes().startswith(PNG_SIGNATURE)


def test_a_drawn_image_over_the_bound_is_refused_rather_than_read_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mesh = tetrahedron()
    monkeypatch.setattr(render_module, "MAX_PNG_BYTES", 16)

    with pytest.raises(RenderError, match="over the limit"):
        render_captioned(mesh, fields(mesh), tmp_path / "big.png", Says(1, True, "a label"))
