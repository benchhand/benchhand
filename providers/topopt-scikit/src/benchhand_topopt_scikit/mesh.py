# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The mesh a ``solver/density`` request names: a gmsh MSH 4.1 ASCII file of linear tetrahedra, read with its ids.

meshio drops the element tags a gmsh file gives, but the group map names elements by those tags
(``SolverMeshId``), so this module reads the two sections the run needs, ``$Nodes`` and ``$Elements``, itself and
skips the rest. The mesh holds only the volume elements: the triangles, lines and points gmsh writes for physical
groups are skipped, since the group map carries membership. Its nodes are the nodes of its volume elements, in the
order of their tags.

The reader holds its memory to the caps (ADR-0026). It reads the file one line at a time, each line at most
``MAX_LINE_BYTES``, and never copies the whole file as text, lines or tokens. It checks each count a header gives
against its cap before it allocates the table for it: ``MAX_NODES`` nodes and ``MAX_ELEMENTS`` tetrahedra. Each
line of a table must hold exactly its numbers: a node tag, three coordinates, or a tag and four nodes. Every tag is
positive, as gmsh numbers them from 1. A tetrahedron whose nodes repeat or don't span a volume is refused. The run is a single-threaded direct solve per iteration, so a
mesh far larger than a part's design space would never finish.

Every failure is a :class:`MeshError` with a message for the request's ``invalid-params``.
"""

from __future__ import annotations

import hashlib
import io
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

MAX_MESH_BYTES = 64 * 1024**2
"""The largest mesh file the provider reads."""
MAX_ELEMENTS = 100_000
"""The most volume elements a run takes. A block of 100,000 tetrahedra peaks at 2.7 GB in its direct solve, under the
process's memory limit (``memory.py``), and twice as many at 6.2 GB."""
MAX_NODES = 100_000
"""The most nodes the mesh's ``$Nodes`` section may hold, those of its triangles and points among them."""
MAX_LINE_BYTES = 64 * 1024
"""The longest line the reader takes: a table line holds at most five numbers, and ``$Entities`` a few hundred."""
MAX_ID = 2**63 - 1
"""The largest tag or count the reader takes: one that fits the tables' 64-bit integers."""
LINEAR_TETRAHEDRON = 4
"""gmsh's element type of a 4-node tetrahedron."""
VOLUME = 3
DEGENERATE = 1e-9
"""A tetrahedron is degenerate when six times its volume is under this share of the cube of its longest edge from
its first node: its four nodes lie in one plane, up to rounding."""


class MeshError(ValueError):
    """The mesh can't be read: the message says why."""


@dataclass(frozen=True)
class Mesh:
    """A tetrahedral mesh with the ids its file gives.

    ``points`` is ``(nodes, 3)`` in mm, in the order of ``node_ids``. ``elements`` is ``(elements, 4)``, indices into
    ``points``, in the order of ``element_ids``, which is the file's order.
    """

    node_ids: NDArray[np.int64]
    points: NDArray[np.float64]
    element_ids: NDArray[np.int64]
    elements: NDArray[np.int64]


def read_bounded(path: str, limit: int, what: str) -> bytes:
    """The bytes of ``path``, a regular file of at most ``limit`` bytes. The path's own entry is opened, so a
    symbolic link is refused rather than followed. It is opened without blocking, so a FIFO with no writer or a
    device is refused by its type rather than waited on. Raises :class:`MeshError`."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as error:
        raise MeshError(f"the input's {what} can't be opened: {error.strerror}") from None
    with os.fdopen(handle, "rb") as stream:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise MeshError(f"the input's {what} is not a regular file")
        os.set_blocking(handle, True)
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise MeshError(f"the input's {what} is over the limit of {limit} bytes")
    return body


def read_mesh(path: str) -> tuple[Mesh, str]:
    """The mesh at ``path`` and the sha256 of its bytes. Raises :class:`MeshError`."""
    body = read_bounded(path, MAX_MESH_BYTES, "mesh")
    return parse_mesh(body), hashlib.sha256(body).hexdigest()


class _Lines:
    """The file's lines, stripped, one at a time: a line over ``MAX_LINE_BYTES`` or one that isn't ASCII is
    refused before it is split."""

    def __init__(self, body: bytes) -> None:
        self._stream = io.BytesIO(body)

    def next(self) -> str | None:
        """The next line, or None at the end of the file."""
        raw = self._stream.readline(MAX_LINE_BYTES + 1)
        if not raw:
            return None
        if len(raw) > MAX_LINE_BYTES:
            raise MeshError(f"the mesh has a line over {MAX_LINE_BYTES} bytes")
        try:
            return raw.decode("ascii").strip()
        except UnicodeDecodeError:
            raise MeshError("the mesh is not an ASCII MSH file") from None

    def take(self, section: str) -> str:
        """The next line of ``section``, which can't end the file."""
        line = self.next()
        if line is None:
            raise MeshError(f"the mesh's ${section} section has no end")
        return line


def _ints(line: str, count: int, malformed: str) -> list[int]:
    """The ``count`` integers of ``line``, each within 64 bits; ``malformed`` is the refusal otherwise."""
    words = line.split()
    if len(words) != count:
        raise MeshError(malformed)
    try:
        values = [int(word) for word in words]
    except ValueError:
        raise MeshError(malformed) from None
    if any(abs(value) > MAX_ID for value in values):
        raise MeshError(malformed)
    return values


def _floats(line: str, malformed: str) -> tuple[float, float, float]:
    words = line.split()
    if len(words) != 3:
        raise MeshError(malformed)
    try:
        return float(words[0]), float(words[1]), float(words[2])
    except ValueError:
        raise MeshError(malformed) from None


def _end(lines: _Lines, section: str, short: str) -> None:
    """The ``$End`` line of ``section``, which must follow its last counted line; ``short`` is the refusal of
    another line there."""
    if lines.take(section) != f"$End{section}":
        raise MeshError(short)


@dataclass
class _Nodes:
    ids: NDArray[np.int64]
    points: NDArray[np.float64]


NODES_SHORT = "the mesh's $Nodes section doesn't hold the nodes its header counts"
NODE_MALFORMED = "the mesh's $Nodes section is malformed"
NODE_TAG_NOT_POSITIVE = "a node tag of the mesh isn't a positive number"


def _positive(values: list[int], refusal: str) -> list[int]:
    """``values``, each a tag, which gmsh numbers from 1 (``SolverMeshId``): ``refusal`` for one under 1."""
    if min(values) < 1:
        raise MeshError(refusal)
    return values


def _nodes(lines: _Lines) -> _Nodes:
    blocks, total, _, _ = _ints(lines.take("Nodes"), 4, NODE_MALFORMED)
    if total < 0 or total > MAX_NODES:
        raise MeshError(f"the mesh has over {MAX_NODES} nodes")
    ids = np.empty(total, np.int64)
    points = np.empty((total, 3), np.float64)
    at = 0
    for _ in range(max(blocks, 0)):
        _dim, _entity, parametric, count = _ints(lines.take("Nodes"), 4, NODE_MALFORMED)
        if parametric:
            raise MeshError("the mesh has parametric node coordinates, which a volume mesh doesn't need")
        if count < 0 or count > total - at:
            raise MeshError(NODES_SHORT)
        for row in range(at, at + count):
            ids[row] = _positive(_ints(lines.take("Nodes"), 1, NODE_MALFORMED), NODE_TAG_NOT_POSITIVE)[0]
        for row in range(at, at + count):
            points[row] = _floats(lines.take("Nodes"), NODE_MALFORMED)
        at += count
    if at != total:
        raise MeshError(NODES_SHORT)
    _end(lines, "Nodes", NODES_SHORT)
    return _Nodes(ids, points)


ELEMENTS_SHORT = "the mesh's $Elements section doesn't hold the elements its header counts"
ELEMENT_MALFORMED = "the mesh's $Elements section is malformed"
TETRAHEDRON_MALFORMED = "a linear tetrahedron of the mesh isn't one tag and four nodes on its line"
TETRAHEDRON_TAG_NOT_POSITIVE = (
    "a linear tetrahedron of the mesh has a tag or a node tag that isn't a positive number"
)


def _volume_block(lines: _Lines, count: int, taken: int) -> NDArray[np.int64]:
    """The ``count`` rows of a block of linear tetrahedra, after ``taken`` others: checked against the cap before
    the table is allocated, and each row checked to be one tag and four nodes."""
    if count > MAX_ELEMENTS - taken:
        raise MeshError(f"the mesh has over {MAX_ELEMENTS} volume elements")
    table = np.empty((count, 5), np.int64)
    for row in range(count):
        table[row] = _positive(
            _ints(lines.take("Elements"), 5, TETRAHEDRON_MALFORMED), TETRAHEDRON_TAG_NOT_POSITIVE
        )
    return table


def _elements(lines: _Lines) -> NDArray[np.int64]:
    """The table of the volume elements: a tag and four node tags per row."""
    blocks, total, _, _ = _ints(lines.take("Elements"), 4, ELEMENT_MALFORMED)
    tables: list[NDArray[np.int64]] = []
    seen = taken = 0
    for _ in range(max(blocks, 0)):
        dim, _entity, kind, count = _ints(lines.take("Elements"), 4, ELEMENT_MALFORMED)
        if count < 0 or count > total - seen:
            raise MeshError(ELEMENTS_SHORT)
        seen += count
        if dim != VOLUME:
            for _ in range(count):
                lines.take("Elements")
            continue
        if kind != LINEAR_TETRAHEDRON:
            raise MeshError(
                f"the mesh has volume elements of gmsh type {kind}; the run takes linear tetrahedra"
            )
        tables.append(_volume_block(lines, count, taken))
        taken += count
    if seen != total:
        raise MeshError(ELEMENTS_SHORT)
    _end(lines, "Elements", ELEMENTS_SHORT)
    return np.concatenate(tables) if tables else np.zeros((0, 5), np.int64)


def _format(lines: _Lines) -> None:
    words = lines.take("MeshFormat").split()
    if len(words) < 2 or words[0] != "4.1" or words[1] != "0":
        raise MeshError("the mesh is not a gmsh MSH 4.1 ASCII file")
    _end(lines, "MeshFormat", "the mesh is not a gmsh MSH 4.1 ASCII file")


def _skip(lines: _Lines, section: str) -> None:
    """Pass over a section the run doesn't read, to its ``$End`` line."""
    while lines.take(section) != f"$End{section}":
        pass


def _section_name(line: str, found: dict[str, object]) -> str:
    """The name of the section ``line`` opens, which must be a new one, and ``$MeshFormat`` first."""
    if not line.startswith("$") or line.startswith("$End"):
        raise MeshError(f"the mesh has {line[:40]!r} outside a section")
    name = line[1:]
    if name in found:
        raise MeshError(f"the mesh has two ${name} sections")
    if not found and name != "MeshFormat":
        raise MeshError("the mesh is not a gmsh MSH 4.1 ASCII file")
    return name


READERS: dict[str, Callable[[_Lines], object]] = {
    "MeshFormat": _format,
    "Nodes": _nodes,
    "Elements": _elements,
}
"""The sections the run reads; the others are skipped."""


def _sections(lines: _Lines) -> tuple[_Nodes, NDArray[np.int64]]:
    """The ``$Nodes`` and ``$Elements`` of the file, whose first section must be ``$MeshFormat``."""
    found: dict[str, object] = {}
    while (line := lines.next()) is not None:
        if line:
            name = _section_name(line, found)
            reader = READERS.get(name)
            found[name] = _skip(lines, name) if reader is None else reader(lines)
    if "MeshFormat" not in found:
        raise MeshError("the mesh is not a gmsh MSH 4.1 ASCII file")
    nodes, elements = found.get("Nodes"), found.get("Elements")
    if not isinstance(nodes, _Nodes) or not isinstance(elements, np.ndarray):
        raise MeshError("the mesh has no $Nodes or no $Elements section")
    return nodes, elements


def parse_mesh(body: bytes) -> Mesh:
    """The mesh of a MSH 4.1 ASCII file's bytes. Raises :class:`MeshError`."""
    nodes, table = _sections(_Lines(body))
    return _assembled(nodes.ids, nodes.points, table[:, 0], table[:, 1:])


def _check_cells(
    element_ids: NDArray[np.int64], points: NDArray[np.float64], elements: NDArray[np.int64]
) -> None:
    """Refuse a tetrahedron that names a node twice or whose nodes lie in one plane."""
    ordered = np.sort(elements, axis=1)
    repeated = np.flatnonzero((ordered[:, 1:] == ordered[:, :-1]).any(axis=1))
    if len(repeated):
        raise MeshError(f"the mesh's element {int(element_ids[repeated[0]])} names one node twice")
    corners = points[elements]
    edges = corners[:, 1:] - corners[:, :1]
    longest = np.linalg.norm(edges, axis=2).max(axis=1)
    flat = np.flatnonzero(np.abs(np.linalg.det(edges)) <= DEGENERATE * longest**3)
    if len(flat):
        raise MeshError(
            f"the mesh's element {int(element_ids[flat[0]])} is degenerate: its four nodes don't span a volume"
        )


def _assembled(
    node_ids: NDArray[np.int64],
    points: NDArray[np.float64],
    element_ids: NDArray[np.int64],
    element_nodes: NDArray[np.int64],
) -> Mesh:
    """The mesh of the parsed sections: only the nodes the volume elements use, sorted by id."""
    if len(element_ids) == 0:
        raise MeshError("the mesh has no volume elements")
    if len(np.unique(node_ids)) != len(node_ids) or len(np.unique(element_ids)) != len(element_ids):
        raise MeshError("the mesh gives two nodes or two elements the same id")
    if not np.isfinite(points).all():
        raise MeshError("the mesh has a node coordinate that isn't a finite number")
    used = np.unique(element_nodes)
    order = np.argsort(node_ids)
    at = np.minimum(np.searchsorted(node_ids, used, sorter=order), max(len(node_ids) - 1, 0))
    if len(node_ids) == 0 or not np.array_equal(node_ids[order[at]], used):
        raise MeshError("a volume element of the mesh names a node the mesh doesn't hold")
    kept = points[order[at]]
    elements = np.searchsorted(used, element_nodes)
    _check_cells(element_ids, kept, elements)
    return Mesh(node_ids=used, points=kept, element_ids=element_ids, elements=elements)
