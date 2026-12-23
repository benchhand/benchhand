# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An independent linear-elastic solve of a tetrahedral mesh, to check the provider's loads and supports against.

It reads the mesh with meshio and the group map as JSON, and shares no code with the provider: its own
constant-strain tetrahedron stiffness, its own force vector (each load spread evenly over its group's nodes, as
``SolverDensityLoad`` says) and its own supports (each held node fixed in every direction). For the fixtures here
node ids are 1 to N in file order, so a node's id is its meshio index plus one.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import meshio
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def _elasticity(e_mpa: float, nu: float) -> np.ndarray:
    scale = e_mpa / ((1 + nu) * (1 - 2 * nu))
    matrix = np.zeros((6, 6))
    matrix[:3, :3] = nu
    np.fill_diagonal(matrix[:3, :3], 1 - nu)
    matrix[3:, 3:] = np.eye(3) * (1 - 2 * nu) / 2
    return scale * matrix


def _stiffness(points: np.ndarray, cells: np.ndarray, e_mpa: float, nu: float) -> Any:
    """The global stiffness of ``cells``, three degrees of freedom per node, x, y and z in turn."""
    corners = points[cells]
    homogeneous = np.concatenate([np.ones((len(cells), 4, 1)), corners], axis=2)
    gradients = np.linalg.inv(homogeneous)[:, 1:, :]  # (cells, 3 directions, 4 nodes)
    volumes = np.abs(np.linalg.det(homogeneous)) / 6.0
    strain = np.zeros((len(cells), 6, 12))
    for node in range(4):
        dx, dy, dz = gradients[:, 0, node], gradients[:, 1, node], gradients[:, 2, node]
        column = 3 * node
        strain[:, 0, column], strain[:, 1, column + 1], strain[:, 2, column + 2] = dx, dy, dz
        strain[:, 3, column], strain[:, 3, column + 1] = dy, dx
        strain[:, 4, column + 1], strain[:, 4, column + 2] = dz, dy
        strain[:, 5, column], strain[:, 5, column + 2] = dz, dx
    local = np.einsum("cji,jk,ckl,c->cil", strain, _elasticity(e_mpa, nu), strain, volumes)
    dofs = (3 * cells[:, :, None] + np.arange(3)).reshape(len(cells), 12)
    rows = np.repeat(dofs, 12, axis=1).ravel()
    columns = np.tile(dofs, (1, 12)).ravel()
    size = 3 * len(points)
    return coo_matrix((local.ravel(), (rows, columns)), shape=(size, size)).tocsr()


def uniform_compliance(
    mesh_path: Path, map_path: Path, case: dict[str, Any], e_mpa: float, nu: float
) -> float:
    """The compliance ``f . u`` in N·mm of the mesh at a uniform Young's modulus ``e_mpa``, held and loaded as
    ``case`` says."""
    mesh = meshio.read(mesh_path)
    points, cells = np.asarray(mesh.points, dtype=float), mesh.cells_dict["tetra"]
    groups = {group["id"]: group for group in json.loads(map_path.read_text(encoding="utf-8"))["groups"]}
    force = np.zeros(3 * len(points))
    for load in case["loads"]:
        nodes = np.asarray(groups[load["group"]]["nodes"]) - 1
        for axis in range(3):
            np.add.at(force, 3 * nodes + axis, load["forceN"][axis] / len(nodes))
    held = np.unique(np.concatenate([np.asarray(groups[group]["nodes"]) - 1 for group in case["held"]]))
    fixed = (3 * held[:, None] + np.arange(3)).ravel()
    free = np.setdiff1d(np.arange(3 * len(points)), fixed)
    stiffness = _stiffness(points, cells, e_mpa, nu)
    displacement = spsolve(stiffness[free][:, free].tocsc(), force[free])
    return float(force[free] @ displacement)
