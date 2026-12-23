# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Writes the ``topopt-cantilever`` fixture: ``cantilever.msh`` and ``cantilever.groups.json`` beside this file.

The design space is a 120 x 40 x 10 mm block (design-v8.7 §14, M3.21), x along its length, y up and z through its
thickness, meshed as gmsh would hand it over: a MSH 4.1 ASCII file of linear tetrahedra, each 5 mm cube split into
six along its main diagonal, with the triangles of each group's faces as a physical surface whose tag is the group
id. The element tags number the triangles first and the tetrahedra after them, as gmsh does, so a tetrahedron's id
is never its index. The groups:

- 1, ``held``, ``fixed_end``: the end face at x = 0;
- 2, ``loaded``, ``load_strip``: the 10 mm strip at the lower edge of the end face at x = 120, y from 0 to 10;
- 3, ``keep``, ``top_pad``: the top face, y = 40, from x = 50 to 70.

gmsh isn't a dependency here (it runs in ``solver-calculix``), so this script writes the mesh itself. Run it with
``uv run --project providers/topopt-scikit python providers/topopt-scikit/tests/fixtures/cantilever.py``; the
output is the same bytes every time.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path

import numpy as np

FOLDER = Path(__file__).resolve().parent
LENGTH, HEIGHT, THICKNESS, SIZE = 120.0, 40.0, 10.0, 5.0
GROUPS = (
    (1, "held", "fixed_end", lambda x, y, z: x == 0.0),
    (2, "loaded", "load_strip", lambda x, y, z: x == LENGTH and y <= 10.0),
    (3, "keep", "top_pad", lambda x, y, z: y == HEIGHT and 50.0 <= x <= 70.0),
)


def block(
    sides: tuple[float, float, float] = (LENGTH, HEIGHT, THICKNESS),
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> tuple[np.ndarray, list[list[int]]]:
    """The nodes of a block of ``sides`` at ``origin``, row by row along x, then y, then z, and the tetrahedra as
    node indices, positively oriented."""
    counts = [round(side / SIZE) for side in sides]
    axes = [
        np.linspace(start, start + side, count + 1)
        for start, side, count in zip(origin, sides, counts, strict=True)
    ]
    points = np.array([(x, y, z) for z in axes[2] for y in axes[1] for x in axes[0]])

    def index(i: int, j: int, k: int) -> int:
        return (k * (counts[1] + 1) + j) * (counts[0] + 1) + i

    tetrahedra = []
    for k, j, i in itertools.product(range(counts[2]), range(counts[1]), range(counts[0])):
        for order in itertools.permutations(range(3)):
            corner = [0, 0, 0]
            path = [index(i, j, k)]
            for axis in order:
                corner[axis] = 1
                path.append(index(i + corner[0], j + corner[1], k + corner[2]))
            edges = points[path[1:]] - points[path[0]]
            if np.linalg.det(edges) < 0:
                path[2], path[3] = path[3], path[2]
            tetrahedra.append(path)
    return points, tetrahedra


def faces(points: np.ndarray, tetrahedra: list[list[int]], inside) -> tuple[list[tuple[int, ...]], list[int]]:
    """The triangles whose three nodes satisfy ``inside``, and the tetrahedron each belongs to."""
    triangles, owners = [], []
    for element, nodes in enumerate(tetrahedra):
        for triangle in itertools.combinations(nodes, 3):
            if all(inside(*points[node]) for node in triangle):
                triangles.append(triangle)
                owners.append(element)
    return triangles, owners


def write() -> None:
    points, tetrahedra = block()
    surfaces = [(group_id, faces(points, tetrahedra, inside)) for group_id, _, _, inside in GROUPS]
    triangle_count = sum(len(triangles) for _, (triangles, _) in surfaces)
    total = triangle_count + len(tetrahedra)
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$PhysicalNames", str(len(GROUPS))]
    lines += [f'2 {group_id} "{feature}"' for group_id, _, feature, _ in GROUPS]
    lines += ["$EndPhysicalNames", "$Nodes", f"1 {len(points)} 1 {len(points)}", f"3 1 0 {len(points)}"]
    lines += [str(node + 1) for node in range(len(points))]
    lines += [" ".join(f"{value:g}" for value in point) for point in points]
    lines += ["$EndNodes", "$Elements", f"{len(GROUPS) + 1} {total} 1 {total}"]
    tag = 1
    for group_id, (triangles, _) in surfaces:
        lines.append(f"2 {group_id} 2 {len(triangles)}")
        for triangle in triangles:
            lines.append(f"{tag} " + " ".join(str(node + 1) for node in triangle))
            tag += 1
    first_tetrahedron = tag
    lines.append(f"3 1 4 {len(tetrahedra)}")
    lines += [
        f"{first_tetrahedron + n} " + " ".join(str(node + 1) for node in t) for n, t in enumerate(tetrahedra)
    ]
    lines.append("$EndElements")
    body = ("\n".join(lines) + "\n").encode()
    (FOLDER / "cantilever.msh").write_bytes(body)
    group_map = {
        "meshSha256": hashlib.sha256(body).hexdigest(),
        "groups": [
            {
                "id": group_id,
                "role": role,
                "feature": feature,
                "nodes": sorted({node + 1 for triangle in triangles for node in triangle}),
                "elements": sorted({owner + first_tetrahedron for owner in owners}),
            }
            for (group_id, role, feature, _), (_, (triangles, owners)) in zip(GROUPS, surfaces, strict=True)
        ],
    }
    (FOLDER / "cantilever.groups.json").write_text(json.dumps(group_map, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write()
