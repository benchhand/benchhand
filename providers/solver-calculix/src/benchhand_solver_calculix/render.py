# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A PNG of the von Mises stress on the deformed mesh (M6.8a; design-v8.8 §M6.8).

PyVista and VTK are this provider's dependencies and its alone (bhn-7np5b): no benchhand package imports them, and the module
imports them when it draws, so the provider starts without them. The image is a picture for a person to look at. It
is never evidence of a check and earns no credit: ``fea.strength`` and ``fea.stiffness`` read ``solver/solve``'s
numbers, never this file.

``solver/render`` (``provider.py``) calls :func:`render_captioned`, which says the mesh level, whether the study
converged, the displacement scale factor and the model's label in the picture and, as the same lines in a JSON array,
in the PNG's ``benchhand-caption`` text chunk (M6.8b, bhn-bn3w.9.23). The owner accepted the render's cost
(docs/phases/m6-8a-pyvista-trial.md), so the libraries ship in every install.
"""

from __future__ import annotations

import json
import math
import struct
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_solver_calculix.inputs import InputError, read_regular
from benchhand_solver_calculix.msh import TETRAHEDRA, Msh
from benchhand_solver_calculix.results import Fields, von_mises

if TYPE_CHECKING:
    import pyvista

LINEAR_TETRAHEDRON = 4
"""gmsh's element type of the linear tetrahedron; the quadratic one is 11."""
VTK_TETRA = 10
VTK_QUADRATIC_TETRA = 24
MAX_PNG_BYTES = 16 * 1024**2
"""The most bytes of the drawn image the provider reads back to caption it: the host's cap of a render artifact."""
SIZE = (800, 600)
"""The image's width and height in pixels."""
WARP_SHARE = 0.1
"""The largest displacement is drawn as this share of the part's bounding diagonal."""
TITLE = "von Mises (MPa)"
CAPTION_KEY = "benchhand-caption"
"""The keyword of the PNG text chunk that holds the lines the picture says, a JSON array of strings."""
_IEND = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))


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
    import numpy  # noqa: PLC0415 - numpy comes with pyvista
    import pyvista  # noqa: PLC0415 - pyvista is imported when it draws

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


def text_chunk(lines: Sequence[str]) -> bytes:
    """The PNG ``tEXt`` chunk that holds ``lines`` as a JSON array of ASCII strings under :data:`CAPTION_KEY`."""
    data = CAPTION_KEY.encode("ascii") + b"\0" + json.dumps(list(lines), ensure_ascii=True).encode("ascii")
    return struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", zlib.crc32(b"tEXt" + data))


def captioned(png: bytes, lines: Sequence[str]) -> bytes:
    """``png`` with the text chunk of ``lines`` just before its ``IEND``. :class:`RenderError` for bytes that don't
    end as a PNG does."""
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or not png.endswith(_IEND):
        raise RenderError("the drawn image isn't a PNG that ends with its IEND chunk")
    return png[: -len(_IEND)] + text_chunk(lines) + _IEND


def render(
    mesh: Msh, fields: Fields, out: Path, *, size: tuple[int, int] = SIZE, lines: Sequence[str] = ()
) -> None:
    """Write the PNG of the von Mises stress on the deformed mesh to ``out``. The displacement is drawn at
    :func:`warp_scale`, so the picture says where the part bends, never by how much. With ``lines``, the picture says
    them in its upper left corner and holds them in its text chunk. Raises :class:`RenderError`."""
    import pyvista  # noqa: PLC0415 - pyvista is imported when it draws

    grid = deformed_grid(mesh, fields, warp_scale(mesh, fields))
    plotter = pyvista.Plotter(off_screen=True, window_size=list(size))
    try:
        plotter.add_mesh(
            grid.extract_surface(algorithm="dataset_surface"),
            scalars="von Mises",
            scalar_bar_args={"title": TITLE},
            show_edges=False,
        )
        if lines:
            plotter.add_text("\n".join(lines), position="upper_left", font_size=12, color="black")
        plotter.camera_position = "iso"
        plotter.screenshot(str(out))
    except RuntimeError as error:
        raise RenderError(f"the host can't draw offscreen: {error}") from error
    finally:
        plotter.close()
    if lines:
        try:
            out.write_bytes(captioned(read_regular(str(out), MAX_PNG_BYTES, "the drawn image"), lines))
        except (InputError, OSError) as error:
            raise RenderError(f"the drawn image can't be captioned: {error}") from error


@dataclass(frozen=True)
class Captioned:
    """What a captioned render said: the displacement's scale factor and each line, top to bottom."""

    scale_factor: float
    lines: tuple[str, ...]
    size: tuple[int, int]


def caption_lines(level: int, converged: bool, scale: float, label: str) -> tuple[str, ...]:
    """The lines a picture says: the mesh level, whether the study converged, the displacement scale and the label.
    None of them claims a strength of the whole part."""
    return (
        f"mesh level {level}",
        "converged" if converged else "not converged",
        f"displacement scale x{scale:.4g}",
        label,
    )


@dataclass(frozen=True)
class Says:
    """What a picture says besides the field: its mesh level, whether the study converged and the model's label."""

    level: int
    converged: bool
    label: str


def render_captioned(mesh: Msh, fields: Fields, out: Path, says: Says) -> Captioned:
    """:func:`render` with the lines of :func:`caption_lines`, which it gives back with the scale factor."""
    scale = warp_scale(mesh, fields)
    lines = caption_lines(says.level, says.converged, scale, says.label)
    render(mesh, fields, out, lines=lines)
    return Captioned(scale, lines, SIZE)
