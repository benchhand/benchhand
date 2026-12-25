# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The meshes, group maps and stand-in ccx the ``solver/solve`` tests share (``test_solve.py``,
``test_solve_results.py``; design-v8.7 §6 Static analysis; M3.16).

``BEAM`` is two linear tetrahedra of a 100 mm beam: element 8 has a face on the held triangle at x = 0, element 9 on
the loaded one at x = 100, and both share node 7 at the middle, 50 mm from either end, so with a 20 mm zone node 7 is
the one node outside it. Each group is a physical surface of the mesh, as ``solver/mesh`` writes it, its tag the
group's id.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_provider.conformance.cases import Kit
from conftest import stand_in

TESTS = Path(__file__).resolve().parent


@dataclass
class Mesh:
    """A MSH 4.1 ASCII mesh of ``nodes``, one volume block of ``elements`` of gmsh type ``kind``, and each
    surface's physical tags and triangles, by the surface's tag."""

    nodes: dict[int, tuple[float, float, float]]
    elements: list[list[int]]
    kind: int = 4
    surfaces: dict[int, tuple[list[int], list[list[int]]]] = field(default_factory=dict)

    def text(self) -> bytes:
        lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$Entities", f"0 0 {len(self.surfaces)} 1"]
        for tag, (physical, _) in self.surfaces.items():
            lines.append(f"{tag} 0 0 0 0 0 0 {len(physical)} {' '.join(map(str, physical))} 0")
        lines += ["1 0 0 0 0 0 0 1 1 0", "$EndEntities"]
        lines += ["$Nodes", f"1 {len(self.nodes)} 1 {max(self.nodes)}", f"3 1 0 {len(self.nodes)}"]
        lines += [*map(str, self.nodes), *(" ".join(map(repr, p)) for p in self.nodes.values())]
        triangle = 2 if self.kind == 4 else 9
        blocks = [(2, tag, triangle, rows) for tag, (_, rows) in self.surfaces.items()]
        blocks.append((3, 1, self.kind, self.elements))
        total = sum(len(rows) for *_, rows in blocks)
        tags = [row[0] for *_, rows in blocks for row in rows]
        lines += ["$EndNodes", "$Elements", f"{len(blocks)} {total} {min(tags)} {max(tags)}"]
        for dim, entity, kind, rows in blocks:
            lines += [f"{dim} {entity} {kind} {len(rows)}", *(" ".join(map(str, row)) for row in rows)]
        return "\n".join([*lines, "$EndElements", ""]).encode("ascii")


def group(id_: int, role: str, nodes: list[int], elements: list[int]) -> dict[str, Any]:
    return {"id": id_, "role": role, "feature": f"feature_{id_}", "nodes": nodes, "elements": elements}


BEAM = Mesh(
    nodes={
        1: (0.0, -5.0, -5.0),
        2: (0.0, 5.0, -5.0),
        3: (0.0, 0.0, 5.0),
        4: (100.0, -5.0, -5.0),
        5: (100.0, 5.0, -5.0),
        6: (100.0, 0.0, 5.0),
        7: (50.0, 0.0, 0.0),
    },
    elements=[[8, 1, 2, 3, 7], [9, 4, 5, 6, 7]],
    surfaces={1: ([1], [[1, 1, 2, 3]]), 2: ([2], [[2, 4, 5, 6]])},
)
MESH = BEAM.text()
DIGEST = hashlib.sha256(MESH).hexdigest()
GROUP_MAP = {
    "meshSha256": DIGEST,
    "groups": [group(1, "held", [1, 2, 3], [8]), group(2, "loaded", [4, 5, 6], [9])],
}
DISPLACEMENT = {str(n): [0.0, 0.0, 0.0] for n in (1, 2, 3)} | {str(n): [0.0, 0.0, -2.0] for n in (4, 5, 6)}
STRESS = {str(n): [1.0, 0.0, 0.0, 0.0, 0.0, 0.0] for n in BEAM.nodes} | {"1": [9.0, 0, 0, 0, 0, 0]}
RESULTS = {
    "displacement": DISPLACEMENT | {"7": [0.0, 0.0, -0.5]},
    "stress": STRESS | {"7": [4.0, 0, 0, 0, 0, 0]},
    "totals": {"HELD": [0.0, 0.0, 10.0], "LOAD2": [0.0, 0.0, -10.0]},
    "force": {str(n): [0.0, 0.0, -10 / 3] for n in (4, 5, 6)}
    | {"1": [50.0, 0.0, 10 / 3], "2": [50.0, 0.0, 10 / 3], "3": [-100.0, 0.0, 10 / 3]},
}
"""What the stand-in "solves": the tip moves 2 mm, node 1 in the zone has the largest stress, 9 MPa, and node 7, the
one node outside it, 4 MPa, and the totals balance the 10 N. The forces at the nodes are the 10 N spread over the
tip's three nodes and a reaction at the held ones that balances it and its 1000 N mm moment about the held face."""


def ccx_stand_in(folder: Path, **settings: Any) -> tuple[Path, Path]:
    """The stand-in ccx in ``folder`` with ``RESULTS`` and ``settings``. Returns the log of its solves and the copy of
    the deck it was given."""
    log, copy = folder / "ccx-runs.jsonl", folder / "deck.inp"
    given = {"log": str(log), "deck": str(copy), **RESULTS, **settings}
    stand_in(
        folder,
        "ccx",
        f"""
        import sys
        sys.path.insert(0, {str(TESTS)!r})
        import ccx_stand_in
        sys.exit(ccx_stand_in.main({given!r}))
        """,
    )
    return log, copy


def solves(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def solve_input(folder: Path, **fields: Any) -> dict[str, Any]:
    """A ``SolverSolveInput`` for a mesh, ``BEAM``'s unless ``mesh_bytes`` is given, its files written in
    ``folder``: 10 N down on group 2, group 1 held, a 20 mm zone. ``map_text`` is the group map's text as it is."""
    mesh, group_map = folder / "beam.msh", folder / "beam.groups.json"
    body = fields.pop("mesh_bytes", MESH)
    mesh.write_bytes(body)
    text = fields.pop("map_text", None)
    group_map.write_text(text or json.dumps(fields.pop("group_map", GROUP_MAP)), encoding="utf-8")
    return {
        "mesh": str(mesh),
        "meshSha256": fields.pop("digest", hashlib.sha256(body).hexdigest()),
        "groupMap": str(group_map),
        "material": {"eMpa": 2000, "nu": 0.35},
        "held": [1],
        "forces": [{"group": 2, "forceN": [0, 0, -10]}],
        "excludeMm": 20,
        **fields,
    }


def call_solve(kit: Kit, folder: Path, **fields: Any) -> dict[str, Any]:
    """The reply to one ``solver/solve`` call with ``solve_input`` and ``fields``."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/solve")
        params["input"] = solve_input(folder, **fields)
        return kit.checked_call(session, "solver/solve", params).message
