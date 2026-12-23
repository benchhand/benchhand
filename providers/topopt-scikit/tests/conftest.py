# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider as the host starts it, ``python -m benchhand_topopt_scikit``, driven by the conformance kit, and
the ``topopt-cantilever`` fixture (``fixtures/cantilever.py``)."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment

FOLDER = Path(__file__).resolve().parents[1]
MANIFEST = FOLDER / "benchhand-provider.toml"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
MESH = FIXTURES / "cantilever.msh"
GROUP_MAP = FIXTURES / "cantilever.groups.json"
MESH_SHA256 = hashlib.sha256(MESH.read_bytes()).hexdigest()
HELD, LOADED, KEPT = 1, 2, 3
TIP = {"id": "tip", "held": [HELD], "loads": [{"group": LOADED, "forceN": [0.0, -100.0, 0.0]}]}
"""The cantilever's load case: held at the end face at x = 0, with 100 N down on the strip at the other end."""


def launch_command(manifest: dict[str, Any]) -> list[str]:
    """The manifest's own ``command``, with this interpreter, which has the provider installed, for ``python``."""
    command = list(manifest["command"])
    if command[0] == "python":
        command[0] = sys.executable
    return command


COMMAND = launch_command(load_manifest(MANIFEST))
METHOD = "solver/density"


@pytest.fixture
def kit(tmp_path: Path) -> Kit:
    scratch = tmp_path / "kit"
    scratch.mkdir()
    return Kit(
        command=COMMAND, scratch=scratch, env=provider_environment([]), manifest=load_manifest(MANIFEST)
    )


def cantilever_input(**changes: Any) -> dict[str, Any]:
    """The ``SolverDensityInput`` of the cantilever at a volume fraction of 0.4, with ``changes``; ``field`` is
    filled in by :func:`call`."""
    return {
        "mesh": str(MESH),
        "meshSha256": MESH_SHA256,
        "groupMap": str(GROUP_MAP),
        "material": {"eMpa": 2000.0, "nu": 0.35},
        "cases": [copy.deepcopy(TIP)],
        "keep": [],
        "volumeFraction": 0.4,
        "filterRadiusMm": 7.5,
        "maxIterations": 200,
        **changes,
    }


def call(
    kit: Kit, density_input: dict[str, Any], field: str = "topopt/density.vtu"
) -> tuple[dict[str, Any], Path]:
    """One ``solver/density`` call on a fresh provider: the reply and the request's ``outDir``. The input's
    ``field`` is ``field`` beneath ``outDir`` unless ``density_input`` names one. The kit checks that the provider
    writes only the artifacts it lists, under ``outDir``."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        params["input"] = {"field": f"{params['outDir']}/{field}", **density_input}
        reply = kit.checked_call(session, METHOD, params)
        return reply.message, Path(params["outDir"])


def group_map_with(tmp_path: Path, change: Any) -> Path:
    """A copy of the cantilever's group map, changed by ``change`` (a function of the parsed map)."""
    value = json.loads(GROUP_MAP.read_text(encoding="utf-8"))
    change(value)
    path = tmp_path / "groups.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def result_of(message: dict[str, Any]) -> dict[str, Any]:
    assert "error" not in message, message
    return message["result"]


def error_of(message: dict[str, Any]) -> tuple[str, str]:
    return message["error"]["data"]["code"], message["error"]["message"]


def mesh_bytes(points: np.ndarray, tetrahedra: list[list[int]]) -> bytes:
    """A MSH 4.1 file of ``points`` (node ids from 1) and ``tetrahedra`` (node indices; element ids from 1), in one
    block each, as gmsh writes one with no physical surfaces."""
    count, cells = len(points), len(tetrahedra)
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$Nodes", f"1 {count} 1 {count}", f"3 1 0 {count}"]
    lines += [str(node + 1) for node in range(count)]
    lines += [" ".join(f"{value:g}" for value in point) for point in points]
    lines += ["$EndNodes", "$Elements", f"1 {cells} 1 {cells}", f"3 1 4 {cells}"]
    lines += [f"{tag + 1} " + " ".join(str(node + 1) for node in cell) for tag, cell in enumerate(tetrahedra)]
    lines.append("$EndElements")
    return ("\n".join(lines) + "\n").encode()


def group_entry(group_id: int, role: str, nodes: np.ndarray, tetrahedra: list[list[int]]) -> dict[str, Any]:
    """A ``SolverGroup`` of the node indices ``nodes``, with the elements that hold one of them."""
    chosen = set(nodes.tolist())
    elements = [tag + 1 for tag, cell in enumerate(tetrahedra) if chosen & set(cell)]
    return {
        "id": group_id,
        "role": role,
        "feature": f"group_{group_id}",
        "nodes": sorted(node + 1 for node in chosen),
        "elements": elements,
    }


def write_problem(
    folder: Path, points: np.ndarray, tetrahedra: list[list[int]], groups: list[dict[str, Any]]
) -> dict[str, Any]:
    """The mesh and group map written to ``folder``: the ``mesh``, ``meshSha256`` and ``groupMap`` of an input."""
    body = mesh_bytes(points, tetrahedra)
    mesh, group_map = folder / "mesh.msh", folder / "groups.json"
    mesh.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    group_map.write_text(json.dumps({"meshSha256": digest, "groups": groups}), encoding="utf-8")
    return {"mesh": str(mesh), "meshSha256": digest, "groupMap": str(group_map)}


def cell_volumes(points: np.ndarray, cells: np.ndarray) -> np.ndarray:
    """Each tetrahedron's volume, from its corners."""
    corners = points[cells]
    return np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6.0
