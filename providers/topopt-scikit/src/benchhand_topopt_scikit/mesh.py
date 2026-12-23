# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The mesh a ``solver/density`` request names: a gmsh MSH 4.1 ASCII file of linear tetrahedra, read with its ids.

meshio drops the element tags a gmsh file gives, but the group map names elements by those tags
(``SolverMeshId``), so this module reads the two sections the run needs, ``$Nodes`` and ``$Elements``, itself and
skips the rest. The mesh holds only the volume elements: the triangles, lines and points gmsh writes for physical
groups are skipped, since the group map carries membership. Its nodes are the nodes of its volume elements, in the
order of their tags.

Every failure is a :class:`MeshError` with a message for the request's ``invalid-params``. The fixed caps bound the
read and the run (ADR-0026): the run is a single-threaded direct solve per iteration, so a mesh far larger than a
part's design space would never finish.
"""

from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

MAX_MESH_BYTES = 256 * 1024**2
"""The largest mesh file the provider reads."""
MAX_ELEMENTS = 200_000
"""The most volume elements a run takes."""
LINEAR_TETRAHEDRON = 4
"""gmsh's element type of a 4-node tetrahedron."""
VOLUME = 3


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
    symbolic link is refused rather than followed. Raises :class:`MeshError`."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise MeshError(f"the input's {what} can't be opened: {error.strerror}") from None
    with os.fdopen(handle, "rb") as stream:
        found = os.fstat(stream.fileno())
        if not stat.S_ISREG(found.st_mode):
            raise MeshError(f"the input's {what} is not a regular file")
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise MeshError(f"the input's {what} is over the limit of {limit} bytes")
    return body


def read_mesh(path: str) -> tuple[Mesh, str]:
    """The mesh at ``path`` and the sha256 of its bytes. Raises :class:`MeshError`."""
    body = read_bounded(path, MAX_MESH_BYTES, "mesh")
    return parse_mesh(body), hashlib.sha256(body).hexdigest()


def parse_mesh(body: bytes) -> Mesh:
    """The mesh of a MSH 4.1 ASCII file's bytes. Raises :class:`MeshError`."""
    try:
        lines = body.decode("ascii").splitlines()
    except UnicodeDecodeError:
        raise MeshError("the mesh is not an ASCII MSH file") from None
    sections = _sections(lines)
    _check_format(sections.get("MeshFormat"))
    if "Nodes" not in sections or "Elements" not in sections:
        raise MeshError("the mesh has no $Nodes or no $Elements section")
    try:
        node_ids, points = _nodes(sections["Nodes"])
        element_ids, element_nodes = _elements(sections["Elements"])
    except MeshError:
        raise
    except (ValueError, IndexError):
        raise MeshError("the mesh's $Nodes or $Elements section is malformed") from None
    return _assembled(node_ids, points, element_ids, element_nodes)


def _sections(lines: list[str]) -> dict[str, list[str]]:
    """Each ``$Name`` ... ``$EndName`` section's lines, by name. An unknown section is kept and never read."""
    sections: dict[str, list[str]] = {}
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        index += 1
        if not line:
            continue
        if not line.startswith("$") or line.startswith("$End"):
            raise MeshError(f"the mesh has {line[:40]!r} outside a section")
        name = line[1:]
        try:
            end = lines.index(f"$End{name}", index)
        except ValueError:
            raise MeshError(f"the mesh's ${name} section has no end") from None
        if name in sections:
            raise MeshError(f"the mesh has two ${name} sections")
        sections[name] = lines[index:end]
        index = end + 1
    return sections


def _check_format(lines: list[str] | None) -> None:
    words = lines[0].split() if lines else []
    if len(words) < 2 or words[0] != "4.1" or words[1] != "0":
        raise MeshError("the mesh is not a gmsh MSH 4.1 ASCII file")


def _numbers(lines: list[str], dtype: type) -> NDArray:
    return np.array(" ".join(lines).split(), dtype=dtype)


def _nodes(lines: list[str]) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    blocks, total = (int(word) for word in lines[0].split()[:2])
    ids: list[NDArray[np.int64]] = []
    coordinates: list[NDArray[np.float64]] = []
    at = 1
    for _ in range(blocks):
        parametric, count = (int(word) for word in lines[at].split()[2:4])
        if parametric:
            raise MeshError("the mesh has parametric node coordinates, which a volume mesh doesn't need")
        ids.append(_numbers(lines[at + 1 : at + 1 + count], np.int64))
        coordinates.append(_numbers(lines[at + 1 + count : at + 1 + 2 * count], np.float64).reshape(count, 3))
        at += 1 + 2 * count
    node_ids = np.concatenate(ids) if ids else np.zeros(0, np.int64)
    if len(node_ids) != total or at != len(lines):
        raise MeshError("the mesh's $Nodes section doesn't hold the nodes its header counts")
    return node_ids, np.concatenate(coordinates) if coordinates else np.zeros((0, 3))


def _elements(lines: list[str]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    blocks, total = (int(word) for word in lines[0].split()[:2])
    rows: list[NDArray[np.int64]] = []
    at, seen = 1, 0
    for _ in range(blocks):
        dim, _entity, kind, count = (int(word) for word in lines[at].split()[:4])
        block = lines[at + 1 : at + 1 + count]
        at += 1 + count
        seen += len(block)
        if dim != VOLUME:
            continue
        if kind != LINEAR_TETRAHEDRON:
            raise MeshError(
                f"the mesh has volume elements of gmsh type {kind}; the run takes linear tetrahedra"
            )
        rows.append(_numbers(block, np.int64).reshape(count, 5))
        if sum(len(row) for row in rows) > MAX_ELEMENTS:
            raise MeshError(f"the mesh has over {MAX_ELEMENTS} volume elements")
    if seen != total or at != len(lines):
        raise MeshError("the mesh's $Elements section doesn't hold the elements its header counts")
    table = np.concatenate(rows) if rows else np.zeros((0, 5), np.int64)
    return table[:, 0], table[:, 1:]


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
    order = np.argsort(node_ids)
    used = np.unique(element_nodes)
    at = np.searchsorted(node_ids, used, sorter=order)
    at = np.minimum(at, len(node_ids) - 1)
    if not np.array_equal(node_ids[order[at]], used):
        raise MeshError("a volume element of the mesh names a node the mesh doesn't hold")
    kept = order[at]
    return Mesh(
        node_ids=used,
        points=points[kept],
        element_ids=element_ids,
        elements=np.searchsorted(used, element_nodes),
    )
