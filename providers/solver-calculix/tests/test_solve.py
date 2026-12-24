# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/solve`` with a stand-in ccx (``ccx_stand_in.py``), on a mesh of the test's own (design-v8.7 §6 Static
analysis; M3.16).

The mesh is two linear tetrahedra of a 100 mm beam: element 8 has a face on the held triangle at x = 0, element 9 on
the loaded one at x = 100, and both share node 7 at the middle, 50 mm from either end, so with a 20 mm zone node 7 is
the one node outside it. ``test_solve_ccx.py`` runs the real ccx.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.deck import Load, Volume, boundary_faces, deck, shares
from benchhand_solver_calculix.msh import parse
from benchhand_solver_calculix.solving import load_mismatch
from benchhand_solver_calculix.zone import Zone, distance_squared
from conftest import provider_kit, stand_in

TESTS = Path(__file__).resolve().parent
NODES = {
    1: (0.0, -5.0, -5.0),
    2: (0.0, 5.0, -5.0),
    3: (0.0, 0.0, 5.0),
    4: (100.0, -5.0, -5.0),
    5: (100.0, 5.0, -5.0),
    6: (100.0, 0.0, 5.0),
    7: (50.0, 0.0, 0.0),
}
ELEMENTS = [[8, 1, 2, 3, 7], [9, 4, 5, 6, 7]]


def msh(nodes: dict[int, tuple[float, ...]], elements: list[list[int]], kind: int = 4) -> bytes:
    """A MSH 4.1 ASCII file of ``nodes`` and one volume block of ``elements`` of gmsh type ``kind``."""
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$Nodes", f"1 {len(nodes)} 1 {max(nodes)}"]
    lines += [f"3 1 0 {len(nodes)}", *map(str, nodes), *(" ".join(map(repr, p)) for p in nodes.values())]
    lines += ["$EndNodes", "$Elements", f"1 {len(elements)} 1 {max(row[0] for row in elements)}"]
    lines += [f"3 1 {kind} {len(elements)}", *(" ".join(map(str, row)) for row in elements)]
    return "\n".join([*lines, "$EndElements", ""]).encode("ascii")


MESH = msh(NODES, ELEMENTS)
DIGEST = hashlib.sha256(MESH).hexdigest()
GROUP_MAP = {
    "meshSha256": DIGEST,
    "groups": [
        {"id": 1, "role": "held", "feature": "fixed_end", "nodes": [1, 2, 3], "elements": [8]},
        {"id": 2, "role": "loaded", "feature": "load_end", "nodes": [4, 5, 6], "elements": [9]},
    ],
}
DISPLACEMENT = {str(n): [0.0, 0.0, 0.0] for n in (1, 2, 3)} | {str(n): [0.0, 0.0, -2.0] for n in (4, 5, 6)}
STRESS = {str(n): [1.0, 0.0, 0.0, 0.0, 0.0, 0.0] for n in NODES} | {"1": [9.0, 0, 0, 0, 0, 0]}
RESULTS = {
    "displacement": DISPLACEMENT | {"7": [0.0, 0.0, -0.5]},
    "stress": STRESS | {"7": [4.0, 0, 0, 0, 0, 0]},
    "totals": {"HELD": [0.0, 0.0, 10.0], "LOAD2": [0.0, 0.0, -10.0]},
}
"""What the stand-in "solves": the tip moves 2 mm, node 1 in the zone has the largest stress, 9 MPa, and node 7, the
one node outside it, 4 MPa, and the totals balance the 10 N."""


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
    """A ``SolverSolveInput`` for the test's mesh, its files written in ``folder``: 10 N down on group 2, group 1
    held, a 20 mm zone."""
    mesh, group_map = folder / "beam.msh", folder / "beam.groups.json"
    mesh.write_bytes(fields.pop("mesh_bytes", MESH))
    group_map.write_text(json.dumps(fields.pop("group_map", GROUP_MAP)), encoding="utf-8")
    return {
        "mesh": str(mesh),
        "meshSha256": DIGEST,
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


@pytest.fixture
def setup(tmp_path: Path, folders: tuple[Path, Path, Path]) -> tuple[Kit, Path, Path]:
    """The provider with only ``PATH``'s folder for tools, the folder for the test's mesh, and that ``PATH``."""
    path, root, work = folders
    return provider_kit(tmp_path, path, root), work, path


def test_a_solve_reads_back_the_largest_displacement_the_stress_outside_the_zone_the_reaction_and_the_resultant(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    log, _ = ccx_stand_in(path)
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith("solver/solve read back one linear static solve")
    assert result["artifacts"] == []
    assert result["output"] == {
        "ccxVersion": "2.23",
        "nodes": 7,
        "forces": [{"group": 2, "appliedN": [0, 0, -10], "resultantN": [0.0, 0.0, -10.0]}],
        "reactionN": [0.0, 0.0, 10.0],
        "maxDisplacementMm": 2.0,
        "maxVonMisesMpa": 4.0,
        "nodesOutsideZone": 1,
    }
    assert solves(log) == [["-i", "job"]]


def test_the_deck_holds_one_static_step_with_the_held_nodes_fixed_and_the_force_spread_over_its_face(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    _, copy = ccx_stand_in(path)
    call_solve(kit, work)
    lines = copy.read_text(encoding="ascii").splitlines()
    assert lines.count("*STEP") == 1
    assert lines.count("*STATIC, SOLVER=SPOOLES") == 1
    assert lines[lines.index("*ELEMENT, TYPE=C3D4, ELSET=EALL") + 1 :][:2] == [
        "8, 1, 2, 3, 7",
        "9, 4, 5, 6, 7",
    ]
    assert lines[lines.index("*NSET, NSET=HELD") + 1 :][:3] == ["1", "2", "3"]
    assert lines[lines.index("*BOUNDARY") + 1] == "HELD, 1, 3, 0"
    assert lines[lines.index("*ELASTIC") + 1] == "2.000000000000e+03, 3.500000000000e-01"
    cloads = lines[lines.index("*CLOAD") + 1 : lines.index("*NODE PRINT, NSET=HELD, TOTALS=ONLY")]
    assert cloads == [f"{node}, 3, -3.333333333333e+00" for node in (4, 5, 6)]


def test_a_second_order_face_puts_its_share_on_its_mid_side_nodes_and_the_deck_writes_ccx_s_node_order() -> (
    None
):
    """A gmsh tetrahedron of order 2 has its mid-side nodes on edges (0 1) (1 2) (2 0) (3 0) (3 2) (3 1); ccx's C3D10
    wants the last two the other way round. A uniform traction on a 6-node triangle loads only its mid-side nodes."""
    nodes = {
        1: (0.0, 0.0, 0.0),
        2: (2.0, 0.0, 0.0),
        3: (0.0, 2.0, 0.0),
        4: (0.0, 0.0, 2.0),
        5: (1.0, 0.0, 0.0),
        6: (1.0, 1.0, 0.0),
        7: (0.0, 1.0, 0.0),
        8: (0.0, 0.0, 1.0),
        9: (0.0, 1.0, 1.0),
        10: (1.0, 0.0, 1.0),
    }
    mesh = parse(msh(nodes, [[11, *nodes]], kind=11))
    volume = Volume(11, {11: tuple(nodes)})
    faces = boundary_faces(volume, [11], frozenset({1, 2, 3, 5, 6, 7}))
    assert [(face.corners, face.mids) for face in faces] == [((1, 2, 3), (5, 6, 7))]
    spread = shares(faces, mesh.nodes)
    assert spread == {5: 1 / 3, 6: 1 / 3, 7: 1 / 3}
    text = deck(
        mesh, volume, {"eMpa": 1.0, "nu": 0.3}, [1, 2, 3], [Load(2, (0.0, 0.0, -3.0), (1, 2, 3), spread)]
    )
    lines = text.splitlines()
    assert lines[lines.index("*ELEMENT, TYPE=C3D10, ELSET=EALL") + 1] == "11, 1, 2, 3, 4, 5, 6, 7, 8, 10, 9"


def test_a_face_two_elements_share_is_inside_the_volume_and_carries_no_load() -> None:
    volume = Volume(4, {1: (1, 2, 3, 4), 2: (1, 2, 3, 5)})
    assert boundary_faces(volume, [1, 2], frozenset({1, 2, 3})) == []


def test_a_solver_that_drops_the_load_is_unknown_with_fea_load_mismatch_and_neither_value(
    setup: tuple[Kit, Path, Path],
) -> None:
    """The reference's dropped load (``test_fea_static.py``, a zero result under a nonzero load): ccx never saw the
    ``*CLOAD`` lines, so nothing moves and the totals are zero."""
    kit, work, path = setup
    zero = {node: [0.0] * len(values) for node, values in RESULTS["displacement"].items()}
    ccx_stand_in(path, displacement=zero, totals={"HELD": [0.0, 0.0, 0.0], "LOAD2": [0.0, 0.0, 0.0]})
    result = call_solve(kit, work)["result"]
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "fea.load_mismatch: ccx's resultant at group 2's nodes, [0.0, 0.0, 0.0] N, is not its force "
        "[0.0, 0.0, -10.0] N within 0.1%",
    }
    assert result["output"] == {
        "ccxVersion": "2.23",
        "nodes": 7,
        "code": "fea.load_mismatch",
        "forces": [{"group": 2, "appliedN": [0, 0, -10], "resultantN": [0.0, 0.0, 0.0]}],
        "reactionN": [0.0, 0.0, 0.0],
        "nodesOutsideZone": 1,
    }


def test_a_reaction_that_doesn_t_balance_the_force_within_a_tenth_of_a_percent_is_fea_load_mismatch(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path, totals={"HELD": [0.0, 0.0, 9.98], "LOAD2": [0.0, 0.0, -10.0]})
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["reason"] == (
        "fea.load_mismatch: ccx's reaction at the held nodes, [0.0, 0.0, 9.98] N, doesn't balance the forces' sum "
        "[0.0, 0.0, -10.0] N within 0.1%"
    )
    assert "maxDisplacementMm" not in result["output"]


@pytest.mark.parametrize(
    ("displacement", "stress"),
    [(0.0, 0.0), (0.002, 0.0), (0.0, 41.0)],
    ids=["nothing", "no-stress", "no-displacement"],
)
def test_a_zero_displacement_or_stress_under_a_nonzero_force_is_a_load_mismatch(
    displacement: float, stress: float
) -> None:
    """The reference's zero-result cases (``test_fea_static.py``, ``LoadApplication``), with loads that balance."""
    loads = [Load(2, (0.0, 0.0, -25_000.0), (4,), {4: 1.0})]
    printed = {"HELD": (0.0, 0.0, 25_000.0), "LOAD2": (0.0, 0.0, -25_000.0)}
    assert load_mismatch(loads, printed, displacement, stress) == (
        "the forces, 25000 N in all, left every displacement or every stress at zero"
    )


def test_a_moving_result_or_a_case_with_no_force_is_no_load_mismatch() -> None:
    moving = [Load(2, (0.0, 0.0, -25_000.0), (4,), {4: 1.0})]
    printed = {"HELD": (0.0, 0.0, 25_000.0), "LOAD2": (0.0, 0.0, -25_000.0)}
    assert load_mismatch(moving, printed, 0.0065, 41.0) is None
    still = [Load(2, (0.0, 0.0, 0.0), (4,), {4: 1.0})]
    assert load_mismatch(still, {"HELD": (0.0, 0.0, 0.0), "LOAD2": (0.0, 0.0, 0.0)}, 0.0, 0.0) is None


def test_a_ccx_that_refuses_the_deck_is_unknown_with_fea_solver_failed_and_no_output(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path, refuse=True)
    result = call_solve(kit, work)["result"]
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "fea.solver_failed: ccx refused to solve the deck: *ERROR in calinput: at least one fatal",
    }
    assert result.get("output") is None


def test_results_without_the_stress_block_are_fea_solver_failed(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, path = setup
    ccx_stand_in(path, omit=["STRESS"])
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["reason"] == (
        "fea.solver_failed: ccx wrote no results the provider can read: ccx's .frd file has no STRESS block"
    )
    assert result.get("output") is None


def test_with_no_ccx_the_solve_is_unknown_with_fea_solver_missing(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, _ = setup
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith(
        "fea.solver_missing: no CalculiX (ccx) in a FreeCAD install"
    )
    assert result.get("output") is None


def _other_digest(map_: dict[str, Any]) -> dict[str, Any]:
    return {**map_, "meshSha256": "0" * 64}


def _node_it_lacks(map_: dict[str, Any]) -> dict[str, Any]:
    return {**map_, "groups": [{**map_["groups"][0], "nodes": [1, 2, 3, 99]}, map_["groups"][1]]}


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"mesh_bytes": MESH + b"\n"}, "the mesh's sha256 is not the input's meshSha256"),
        (
            {"group_map": _other_digest(GROUP_MAP)},
            "the group map is of another mesh: its meshSha256 is not the input's",
        ),
        (
            {"group_map": _node_it_lacks(GROUP_MAP)},
            "the group map's group 1 names a node or element the mesh lacks",
        ),
        ({"held": [2]}, "the input's held names group 2, which is not a held group of the group map"),
        (
            {"forces": [{"group": 3, "forceN": [0, 0, -10]}]},
            "the input's forces names group 3, which is not a loaded group of the group map",
        ),
        (
            {"forces": [{"group": 2, "forceN": [0, 0, -5]}, {"group": 2, "forceN": [0, 0, -5]}]},
            "the input's forces names one group twice",
        ),
    ],
    ids=[
        "mesh-digest",
        "map-of-another-mesh",
        "map-node-not-in-mesh",
        "held-not-held",
        "force-not-loaded",
        "twice",
    ],
)
def test_a_request_the_mesh_and_map_don_t_bear_out_is_invalid_params_before_ccx_starts(
    setup: tuple[Kit, Path, Path], fields: dict[str, Any], message: str
) -> None:
    kit, work, path = setup
    log, _ = ccx_stand_in(path)
    reply = call_solve(kit, work, **fields)
    assert reply["error"]["data"]["code"] == "invalid-params"
    assert reply["error"]["message"] == message
    assert solves(log) == []


def test_a_node_within_the_zone_s_distance_of_a_triangle_is_in_it_and_one_past_it_is_not() -> None:
    triangle = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    zone = Zone([triangle], 5.0)
    assert zone.holds((2.0, 2.0, 4.999))
    assert not zone.holds((2.0, 2.0, 5.001))
    assert zone.holds((-2.999, -4.0, 0.0))
    assert not zone.holds((-3.0, -4.0, 0.1))
    assert distance_squared((10.0, 10.0, 0.0), *triangle) == pytest.approx(50.0)
    assert math.isclose(distance_squared((1.0, 1.0, -2.0), *triangle), 4.0)
