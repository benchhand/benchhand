# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The volume elements of a topology run's mesh, as the core reads them (design-v8.7 §6 Topology optimisation; C-25;
M3.21).

``solver/mesh`` writes a gmsh MSH 4.1 ASCII file, and ``topopt-scikit`` runs on its linear tetrahedra
(``benchhand_topopt_scikit.mesh``). The core reads the same two sections, ``$Nodes`` and ``$Elements``, with the
standard library, so it knows the mesh's own element ids and the volume of each: the field must hold exactly those
ids, and the share of the volume the field keeps is weighed by them. Every other section is skipped, and so are the
triangles, lines and points gmsh writes for the physical groups.

The reader holds its memory to the caps the provider reads under (ADR-0026): the host has held the file to its role's
64 MiB, each line is at most ``MAX_LINE_BYTES`` and each count a header gives is checked against its cap,
``MAX_NODES`` nodes and ``MAX_ELEMENTS`` tetrahedra, before any row is read. Each row must hold exactly its numbers,
every tag is 1 or more and is listed once, a tetrahedron names four nodes the file holds, each coordinate is finite,
and the volume of the mesh is positive. Anything else is a :class:`MshError`."""

from __future__ import annotations

import io
import math
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["MAX_ELEMENTS", "MAX_NODES", "MeshCells", "MshError", "read_cells"]

MAX_NODES = 100_000
"""The most nodes the ``$Nodes`` section may hold: ``topopt-scikit``'s own cap."""
MAX_ELEMENTS = 100_000
"""The most volume elements: ``topopt-scikit``'s own cap."""
MAX_LINE_BYTES = 64 * 1024
MAX_TAG = 2**63 - 1
TETRAHEDRON = 4
"""gmsh's element type of a linear, 4-node tetrahedron."""
_VOLUME = 3
_FORMAT = "the mesh is not a gmsh MSH 4.1 ASCII file"


class MshError(ValueError):
    """The mesh isn't an MSH 4.1 ASCII file of linear tetrahedra the core reads: the message says why."""


@dataclass(frozen=True)
class MeshCells:
    """The mesh's volume elements: the ``volume`` of each by its id, in the file's order, and the ids of the
    ``nodes`` they use."""

    volume: dict[int, float]
    nodes: frozenset[int]


class _Lines:
    def __init__(self, body: bytes) -> None:
        self._stream = io.BytesIO(body)

    def next(self) -> str | None:
        raw = self._stream.readline(MAX_LINE_BYTES + 1)
        if not raw:
            return None
        if len(raw) > MAX_LINE_BYTES:
            raise MshError(f"the mesh has a line over {MAX_LINE_BYTES} bytes")
        try:
            return raw.decode("ascii").strip()
        except UnicodeDecodeError:
            raise MshError("the mesh isn't ASCII") from None

    def take(self, section: str) -> str:
        line = self.next()
        if line is None:
            raise MshError(f"the mesh's ${section} section has no end")
        return line


def _ints(line: str, count: int, section: str) -> list[int]:
    words = line.split()
    try:
        values = [int(word) for word in words]
    except ValueError:
        values = []
    if len(values) != count or any(abs(value) > MAX_TAG for value in values):
        raise MshError(f"the mesh's ${section} section is malformed")
    return values


def _tag(value: int, section: str) -> int:
    if value < 1:
        raise MshError(f"a tag of the mesh's ${section} section isn't 1 or more")
    return value


def _point(line: str) -> tuple[float, float, float]:
    words = line.split()
    try:
        point = tuple(float(word) for word in words)
    except ValueError:
        point = ()
    if len(point) != 3 or not all(math.isfinite(each) for each in point):
        raise MshError("a node of the mesh isn't three finite coordinates")
    return point[0], point[1], point[2]


def _end(lines: _Lines, section: str) -> None:
    if lines.take(section) != f"$End{section}":
        raise MshError(f"the mesh's ${section} section doesn't hold the rows its header counts")


def _nodes(lines: _Lines) -> dict[int, tuple[float, float, float]]:
    blocks, total, _, _ = _ints(lines.take("Nodes"), 4, "Nodes")
    if not 0 <= total <= MAX_NODES:
        raise MshError(f"the mesh has over {MAX_NODES} nodes")
    points: dict[int, tuple[float, float, float]] = {}
    left = total
    for _ in range(max(blocks, 0)):
        _dim, _entity, parametric, count = _ints(lines.take("Nodes"), 4, "Nodes")
        if parametric or not 0 <= count <= left:
            raise MshError("the mesh's $Nodes section has a parametric block or more nodes than it counts")
        tags = [_tag(_ints(lines.take("Nodes"), 1, "Nodes")[0], "Nodes") for _ in range(count)]
        for tag in tags:
            if tag in points:
                raise MshError(f"the mesh lists node {tag} twice")
            points[tag] = _point(lines.take("Nodes"))
        left -= count
    if left:
        raise MshError("the mesh's $Nodes section doesn't hold the nodes its header counts")
    _end(lines, "Nodes")
    return points


def _elements(lines: _Lines) -> list[list[int]]:
    blocks, total, _, _ = _ints(lines.take("Elements"), 4, "Elements")
    rows: list[list[int]] = []
    left = total
    for _ in range(max(blocks, 0)):
        dim, _entity, kind, count = _ints(lines.take("Elements"), 4, "Elements")
        if not 0 <= count <= left:
            raise MshError("the mesh's $Elements section holds more elements than it counts")
        left -= count
        if dim != _VOLUME:
            for _ in range(count):
                lines.take("Elements")
            continue
        if kind != TETRAHEDRON:
            raise MshError(f"the mesh has volume elements of gmsh type {kind}, not linear tetrahedra")
        if count > MAX_ELEMENTS - len(rows):
            raise MshError(f"the mesh has over {MAX_ELEMENTS} volume elements")
        rows.extend(
            [_tag(each, "Elements") for each in _ints(lines.take("Elements"), 5, "Elements")]
            for _ in range(count)
        )
    if left:
        raise MshError("the mesh's $Elements section doesn't hold the elements its header counts")
    _end(lines, "Elements")
    return rows


def _format(lines: _Lines) -> None:
    words = lines.take("MeshFormat").split()
    if words[:2] != ["4.1", "0"]:
        raise MshError(_FORMAT)
    _end(lines, "MeshFormat")


def _skip(lines: _Lines, section: str) -> None:
    while lines.take(section) != f"$End{section}":
        pass


_READERS: dict[str, Callable[[_Lines], object]] = {
    "MeshFormat": _format,
    "Nodes": _nodes,
    "Elements": _elements,
}


def _sections(body: bytes) -> dict[str, object]:
    lines, found = _Lines(body), {}
    while (line := lines.next()) is not None:
        if not line:
            continue
        if not line.startswith("$") or line.startswith("$End"):
            raise MshError(f"the mesh has {line[:40]!r} outside a section")
        name = line[1:]
        if name in found or (not found and name != "MeshFormat"):
            raise MshError(f"{_FORMAT}: its ${name} section is out of place or twice")
        reader = _READERS.get(name)
        found[name] = _skip(lines, name) if reader is None else reader(lines)
    if "Nodes" not in found or "Elements" not in found:
        raise MshError("the mesh has no $Nodes or no $Elements section")
    return found


def _volume(corners: list[tuple[float, float, float]]) -> float:
    (ax, ay, az), *rest = corners
    (bx, by, bz), (cx, cy, cz), (dx, dy, dz) = ((x - ax, y - ay, z - az) for x, y, z in rest)
    return abs(bx * (cy * dz - cz * dy) - by * (cx * dz - cz * dx) + bz * (cx * dy - cy * dx)) / 6.0


def read_cells(body: bytes) -> MeshCells:
    """The volume elements of the MSH 4.1 ASCII bytes ``body``. Raises :class:`MshError`."""
    found = _sections(body)
    points: dict[int, tuple[float, float, float]] = found["Nodes"]  # type: ignore[assignment]
    rows: list[list[int]] = found["Elements"]  # type: ignore[assignment]
    volume: dict[int, float] = {}
    used: set[int] = set()
    for tag, *nodes in rows:
        if tag in volume:
            raise MshError(f"the mesh lists element {tag} twice")
        if any(node not in points for node in nodes):
            raise MshError(f"the mesh's element {tag} names a node the mesh doesn't hold")
        volume[tag] = _volume([points[node] for node in nodes])
        used.update(nodes)
    total = math.fsum(volume.values())
    if not volume or not (math.isfinite(total) and total > 0):
        raise MshError("the mesh has no volume elements, or no volume")
    return MeshCells(volume, frozenset(used))
