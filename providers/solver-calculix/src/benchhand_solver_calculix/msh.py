# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A gmsh MSH 4.1 ASCII file, read into its nodes and its element blocks (design-v8.7 §6 Static analysis; M3.15).

The provider reads two meshes gmsh writes for a ``solver/mesh`` request: the surface mesh that resolves each feature
to faces (``faces``) and the volume mesh it returns (``meshing``), and ``solver/solve`` reads the core's copy of the latter
(``solving``). Only ``$MeshFormat``, ``$Entities``, ``$Nodes`` and ``$Elements`` are read, and the other sections are
skipped. Each element block keeps the tag of the gmsh entity it lies on, which is how a surface's triangles are told
apart, and each row is an element's tag and its nodes. ``$Entities`` gives each entity's physical tags: a physical
surface of a ``solver/mesh`` mesh is a group, its tag the group's id, so a group's triangles are those of the blocks
on the surfaces that carry its tag.

The file is read whole, at most ``MAX_MESH_BYTES``, since a mesh past that would not be solved in the provider's
bounds. A line that breaks the format, a count a section doesn't hold, an element type the provider doesn't take or
an element that names a node the file lacks is a :class:`MshError`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

MAX_MESH_BYTES = 256 * 1024**2
"""The largest mesh the provider reads: a second-order mesh of a part at its finest level is tens of megabytes."""

NODES_PER_TYPE = {15: 1, 1: 2, 8: 3, 2: 3, 9: 6, 4: 4, 11: 10}
"""The gmsh element types the provider takes and their node counts: a point, linear and quadratic lines, triangles
and tetrahedra."""
TRIANGLES = (2, 9)
TETRAHEDRA = (4, 11)
"""The linear and the quadratic tetrahedron, whose first four nodes are its corners."""


class MshError(ValueError):
    """The mesh breaks the MSH 4.1 ASCII format, or holds what the provider doesn't take: the message says why."""


@dataclass(frozen=True)
class Block:
    """The elements of one type on one gmsh entity: ``rows`` holds each element's tag and then its node tags."""

    dim: int
    entity: int
    kind: int
    rows: tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class Msh:
    nodes: dict[int, tuple[float, float, float]]
    blocks: tuple[Block, ...]
    physical: Mapping[tuple[int, int], tuple[int, ...]] = field(default_factory=dict)
    """The physical tags of each entity, by its dimension and tag, from ``$Entities``."""

    def of_dim(self, dim: int) -> Iterator[Block]:
        return (block for block in self.blocks if block.dim == dim)

    def of_physical(self, dim: int, tag: int) -> Iterator[Block]:
        """The blocks of dimension ``dim`` on an entity of the physical group ``tag``."""
        return (block for block in self.of_dim(dim) if tag in self.physical.get((dim, block.entity), ()))


class _Lines:
    def __init__(self, text: str) -> None:
        self._lines = iter(text.splitlines())

    def next(self, section: str) -> str:
        line = next(self._lines, None)
        if line is None:
            raise MshError(f"the mesh's ${section} section has no end")
        return line.strip()

    def __iter__(self) -> Iterator[str]:
        return (line.strip() for line in self._lines)


def _ints(line: str, count: int | None, section: str) -> list[int]:
    try:
        values = [int(word) for word in line.split()]
    except ValueError:
        raise MshError(f"the mesh's ${section} section is malformed") from None
    if count is not None and len(values) != count:
        raise MshError(f"the mesh's ${section} section is malformed")
    return values


def _point(line: str) -> tuple[float, float, float]:
    words = line.split()
    try:
        x, y, z = (float(word) for word in words)
    except ValueError:
        raise MshError("the mesh's $Nodes section is malformed") from None
    return x, y, z


def _format(lines: _Lines) -> None:
    words = lines.next("MeshFormat").split()
    if words[:2] != ["4.1", "0"] or lines.next("MeshFormat") != "$EndMeshFormat":
        raise MshError("the mesh is not a gmsh MSH 4.1 ASCII file")


def _nodes(lines: _Lines) -> dict[int, tuple[float, float, float]]:
    blocks, total, _, _ = _ints(lines.next("Nodes"), 4, "Nodes")
    nodes: dict[int, tuple[float, float, float]] = {}
    for _ in range(blocks):
        _dim, _entity, parametric, count = _ints(lines.next("Nodes"), 4, "Nodes")
        if parametric:
            raise MshError("the mesh has parametric node coordinates")
        tags = [_ints(lines.next("Nodes"), 1, "Nodes")[0] for _ in range(count)]
        for tag in tags:
            nodes[tag] = _point(lines.next("Nodes"))
    if len(nodes) != total or lines.next("Nodes") != "$EndNodes":
        raise MshError("the mesh's $Nodes section doesn't hold the nodes its header counts")
    return nodes


def _block(lines: _Lines) -> Block:
    dim, entity, kind, count = _ints(lines.next("Elements"), 4, "Elements")
    width = NODES_PER_TYPE.get(kind)
    if width is None:
        raise MshError(f"the mesh has elements of gmsh type {kind}, which the provider doesn't take")
    rows = tuple(tuple(_ints(lines.next("Elements"), 1 + width, "Elements")) for _ in range(count))
    return Block(dim, entity, kind, rows)


def _elements(lines: _Lines) -> tuple[Block, ...]:
    count, total, _, _ = _ints(lines.next("Elements"), 4, "Elements")
    blocks = tuple(_block(lines) for _ in range(count))
    if sum(len(block.rows) for block in blocks) != total or lines.next("Elements") != "$EndElements":
        raise MshError("the mesh's $Elements section doesn't hold the elements its header counts")
    return blocks


def _entity(line: str, dim: int) -> tuple[int, tuple[int, ...]]:
    """An entity's tag and its physical tags, from its line of ``$Entities``: a point gives its coordinates, any other
    entity its bounding box, then the count of its physical tags and the tags."""
    words = line.split()
    start = 4 if dim == 0 else 7
    try:
        count = int(words[start])
        tags = tuple(int(word) for word in words[start + 1 : start + 1 + count])
        tag = int(words[0])
    except (ValueError, IndexError):
        raise MshError("the mesh's $Entities section is malformed") from None
    if len(tags) != count:
        raise MshError("the mesh's $Entities section is malformed")
    return tag, tags


def _entities(lines: _Lines) -> dict[tuple[int, int], tuple[int, ...]]:
    counts = _ints(lines.next("Entities"), 4, "Entities")
    physical: dict[tuple[int, int], tuple[int, ...]] = {}
    for dim, count in enumerate(counts):
        for _ in range(count):
            tag, tags = _entity(lines.next("Entities"), dim)
            if (dim, tag) in physical:
                raise MshError(f"the mesh's $Entities section gives the entity ({dim}, {tag}) twice")
            physical[(dim, tag)] = tags
    if lines.next("Entities") != "$EndEntities":
        raise MshError("the mesh's $Entities section doesn't hold the entities its header counts")
    return physical


def _skip(lines: _Lines, section: str) -> None:
    while lines.next(section) != f"$End{section}":
        pass


def _section_name(line: str, found: dict[str, object]) -> str:
    """The name of the section ``line`` opens, which must be a new one, and ``$MeshFormat`` first."""
    if not line.startswith("$") or line.startswith("$End") or line[1:] in found:
        raise MshError(f"the mesh has {line[:40]!r} outside a section, or a section twice")
    if not found and line != "$MeshFormat":
        raise MshError("the mesh is not a gmsh MSH 4.1 ASCII file")
    return line[1:]


def _sections(lines: _Lines) -> dict[str, object]:
    readers = {"MeshFormat": _format, "Entities": _entities, "Nodes": _nodes, "Elements": _elements}
    found: dict[str, object] = {}
    for line in lines:
        if line:
            name = _section_name(line, found)
            found[name] = readers[name](lines) if name in readers else _skip(lines, name)
    return found


def parse(body: bytes) -> Msh:
    """The nodes and element blocks of a MSH 4.1 ASCII file's bytes. Raises :class:`MshError`."""
    if len(body) > MAX_MESH_BYTES:
        raise MshError(f"the mesh is over the limit of {MAX_MESH_BYTES} bytes")
    try:
        lines = _Lines(body.decode("ascii"))
    except UnicodeDecodeError:
        raise MshError("the mesh is not an ASCII MSH file") from None
    found = _sections(lines)
    nodes, blocks = found.get("Nodes"), found.get("Elements")
    if not isinstance(nodes, dict) or not isinstance(blocks, tuple):
        raise MshError("the mesh has no $Nodes or no $Elements section")
    _check_references(nodes, blocks)
    physical = found.get("Entities")
    return Msh(nodes, blocks, physical if isinstance(physical, dict) else {})


def _check_references(nodes: dict[int, tuple[float, float, float]], blocks: tuple[Block, ...]) -> None:
    for block in blocks:
        for row in block.rows:
            if any(node not in nodes for node in row[1:]):
                raise MshError(f"the mesh's element {row[0]} names a node the mesh doesn't hold")
