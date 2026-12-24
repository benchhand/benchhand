# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A PNG of the von Mises stress on the deformed mesh (M6.8a, a trial; design-v8.8 §M6.8).

PyVista and VTK are this provider's alone (the ``render`` extra): no benchhand package imports them, and the module
imports them when it draws, so the provider starts without them. The image is a picture for a person to look at. It
is never evidence of a check and earns no credit: ``fea.strength`` and ``fea.stiffness`` read ``solver/solve``'s
numbers, never this file.

Nothing calls the module yet. The trial measures the render time, whether two runs write the same bytes and what the
wheels weigh (docs/phases/m6-8a-pyvista-trial.md); no hook writes the image until the owner accepts them.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_solver_calculix.msh import TETRAHEDRA, Msh
from benchhand_solver_calculix.results import Fields, von_mises

if TYPE_CHECKING:
    import pyvista

LINEAR_TETRAHEDRON = 4
"""gmsh's element type of the linear tetrahedron; the quadratic one is 11."""
VTK_TETRA = 10
VTK_QUADRATIC_TETRA = 24
SIZE = (800, 600)
"""The image's width and height in pixels."""
WARP_SHARE = 0.1
"""The largest displacement is drawn as this share of the part's bounding diagonal."""
TITLE = "von Mises (MPa)"


class RenderError(ValueError):
    """The mesh or the results can't be drawn, or the host can't draw: the message says why."""


def _vtk_order(kind: int, nodes: tuple[int, ...]) -> tuple[int, ...]:
    """The element's nodes in VTK's order. A quadratic tetrahedron's last two mid-side nodes swap, as in the deck."""
    if kind == LINEAR_TETRAHEDRON:
        return nodes
    return (*nodes[:8], nodes[9], nodes[8])


def _volume_elements(mesh: Msh) -> list[tuple[int, tuple[int, ...]]]:
    """Each tetrahedron of the mesh as its gmsh type and its node tags, in file order."""
    found = [
        (block.kind, row[1:]) for block in mesh.of_dim(3) if block.kind in TETRAHEDRA for row in block.rows
    ]
    if not found:
        raise RenderError("the mesh holds no tetrahedron to draw")
    return found


def warp_scale(mesh: Msh, fields: Fields) -> float:
    """The factor that draws the largest displacement as ``WARP_SHARE`` of the bounding diagonal, or 1 for a part
    that didn't move."""
    points = list(mesh.nodes.values())
    diagonal = math.dist(
        [min(point[axis] for point in points) for axis in range(3)],
        [max(point[axis] for point in points) for axis in range(3)],
    )
    largest = max((math.hypot(*row[:3]) for row in fields.displacement.values()), default=0.0)
    if largest == 0.0 or diagonal == 0.0:
        return 1.0
    return WARP_SHARE * diagonal / largest


def _row(table: dict[int, tuple[float, ...]], node: int, what: str) -> tuple[float, ...]:
    try:
        row = table[node]
    except KeyError:
        raise RenderError(f"the {what} of node {node} is missing") from None
    if not all(math.isfinite(value) for value in row):
        raise RenderError(f"the {what} of node {node} isn't a finite number")
    return row


def deformed_grid(mesh: Msh, fields: Fields, scale: float) -> pyvista.UnstructuredGrid:
    """The mesh's tetrahedra with each node moved by ``scale`` times its displacement, and the von Mises stress at
    each node as the point data ``von Mises``. Raises :class:`RenderError`."""
    import numpy  # noqa: PLC0415 - numpy comes with pyvista, the render extra
    import pyvista  # noqa: PLC0415 - the render extra, imported when it draws

    elements = _volume_elements(mesh)
    tags = sorted({tag for _, nodes in elements for tag in nodes})
    index = {tag: position for position, tag in enumerate(tags)}
    try:
        base = [mesh.nodes[tag] for tag in tags]
    except KeyError as missing:
        raise RenderError(f"the mesh's node {missing.args[0]} has no coordinates") from None
    moved = [
        [
            coordinate + scale * shift
            for coordinate, shift in zip(point, _row(fields.displacement, tag, "displacement"), strict=False)
        ]
        for tag, point in zip(tags, base, strict=True)
    ]
    cells: list[int] = []
    types: list[int] = []
    for kind, nodes in elements:
        cells += [len(nodes), *(index[tag] for tag in _vtk_order(kind, nodes))]
        types.append(VTK_TETRA if kind == LINEAR_TETRAHEDRON else VTK_QUADRATIC_TETRA)
    grid = pyvista.UnstructuredGrid(
        numpy.array(cells, dtype=numpy.int64), numpy.array(types, dtype=numpy.uint8), numpy.array(moved)
    )
    grid.point_data["von Mises"] = numpy.array(
        [von_mises(_row(fields.stress, tag, "stress")) for tag in tags]
    )
    return grid


def render(mesh: Msh, fields: Fields, out: Path, *, size: tuple[int, int] = SIZE) -> None:
    """Write the PNG of the von Mises stress on the deformed mesh to ``out``. The displacement is drawn at
    :func:`warp_scale`, so the picture says where the part bends, never by how much. Raises :class:`RenderError`."""
    import pyvista  # noqa: PLC0415 - the render extra, imported when it draws

    grid = deformed_grid(mesh, fields, warp_scale(mesh, fields))
    plotter = pyvista.Plotter(off_screen=True, window_size=list(size))
    try:
        plotter.add_mesh(
            grid.extract_surface(algorithm="dataset_surface"),
            scalars="von Mises",
            scalar_bar_args={"title": TITLE},
            show_edges=False,
        )
        plotter.camera_position = "iso"
        plotter.screenshot(str(out))
    except RuntimeError as error:
        raise RenderError(f"the host can't draw offscreen: {error}") from error
    finally:
        plotter.close()
