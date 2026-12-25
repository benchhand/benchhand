# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/solve`` with a stand-in ccx (``ccx_stand_in.py``), on meshes of the test's own (``solve_cases.py``;
design-v8.7 §6 Static analysis; M3.16): the deck, its faces and loads, the zone, the load checks and the refusals
before ccx starts. ``test_solve_results.py`` reads results back; ``test_solve_ccx.py`` runs the real ccx.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.deck import (
    MARK_PLACEHOLDER,
    DeckError,
    Volume,
    deck,
    face_index,
    group_faces,
    shares,
)
from benchhand_solver_calculix.identity import solved_sha256
from benchhand_solver_calculix.inputs import InputError
from benchhand_solver_calculix.msh import parse
from benchhand_solver_calculix.solving import Balance, Target, load_mismatch, prepare
from benchhand_solver_calculix.zone import Zone, distance_squared
from solve_cases import (
    BEAM,
    DIGEST,
    GROUP_MAP,
    MESH,
    Mesh,
    call_solve,
    ccx_stand_in,
    group,
    solve_input,
    solves,
)


def test_a_solve_reads_back_the_largest_displacement_the_stress_outside_the_zone_the_reaction_and_the_resultant(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    log, _ = ccx_stand_in(path)
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith("solver/solve read back one linear static solve")
    assert result["artifacts"] == []
    identity = solved_sha256(
        DIGEST,
        hashlib.sha256(json.dumps(GROUP_MAP).encode()).hexdigest(),
        {"eMpa": 2000, "nu": 0.35},
        [1],
        [{"group": 2, "forceN": [0, 0, -10]}],
        20,
    )
    assert result["output"].pop("solvedSha256") == identity
    [check] = result["output"].pop("forces")
    assert check == {
        "group": 2,
        "appliedN": [0, 0, -10],
        "expectedN": [0.0, 0.0, pytest.approx(-10.0, rel=1e-12)],
        "resultantN": [0.0, 0.0, -10.0],
    }
    # The held face's own triangle, 10 mm wide and 10 high, carries the tip's 10 N and its 1000 N mm moment: M c / I
    # with I = b h³ / 36 and c = 2 h / 3 is 24 MPa, with 1.5 times the mean shear of 10 N over 50 mm², to the six
    # digits the stand-in prints each force with.
    held, loaded = result["output"].pop("sections")
    assert held["nominalMpa"] == pytest.approx(math.sqrt(24.0**2 + 3 * (1.5 * 10 / 50) ** 2), rel=1e-5)
    assert held["cut"] == {
        "axis": "x",
        "atMm": 0.0,
        "areaMm2": pytest.approx(50.0),
        "axialN": 0.0,
        "shearN": pytest.approx(10.0, rel=1e-5),
        "bendingNmm": pytest.approx(1000.0, rel=1e-5),
        "torsionNmm": pytest.approx(0.0, abs=1e-6),
    }
    assert loaded["group"] == 2 and loaded["cuts"] > 0 and "nominalMpa" in loaded
    assert result["output"] == {
        "ccxVersion": "2.23",
        "nodes": 7,
        "reactionN": [0.0, 0.0, 10.0],
        "maxDisplacementMm": 2.0,
        "maxVonMisesMpa": 4.0,
        "peakClearanceMm": 50.0,
        "nodesOutsideZone": 1,
        "bands": [{"group": 1, "nodes": 0}, {"group": 2, "nodes": 0}],
    }
    assert solves(log) == [["-i", "job"]]


def test_each_held_and_loaded_group_s_band_holds_the_nodes_outside_the_zone_within_twice_its_distance(
    setup: tuple[Kit, Path, Path],
) -> None:
    """Node 7 lies 50 mm from either end: outside a 30 mm zone and within 60 mm of both groups' faces, so each band
    holds it with its 4 MPa, the held group's first."""
    kit, work, path = setup
    ccx_stand_in(path)
    output = call_solve(kit, work, excludeMm=30)["result"]["output"]
    assert (output["nodesOutsideZone"], output["maxVonMisesMpa"]) == (1, 4.0)
    assert output["bands"] == [
        {"group": 1, "nodes": 1, "maxVonMisesMpa": 4.0},
        {"group": 2, "nodes": 1, "maxVonMisesMpa": 4.0},
    ]


def _cloads(text: str) -> dict[tuple[int, int], float]:
    lines = text.splitlines()
    start = lines.index("*CLOAD") + 1
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("*"))
    return {
        (int(n), int(axis)): float(value) for n, axis, value in (line.split(",") for line in lines[start:end])
    }


def test_the_deck_holds_one_static_step_with_the_held_nodes_fixed_and_the_force_spread_over_its_face(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    _, copy = ccx_stand_in(path)
    call_solve(kit, work)
    text = copy.read_text(encoding="ascii")
    lines = text.splitlines()
    assert lines.count("*STEP") == 1
    assert lines.count("*STATIC, SOLVER=SPOOLES") == 1
    assert lines[lines.index("*ELEMENT, TYPE=C3D4, ELSET=EALL") + 1 :][:2] == [
        "8, 1, 2, 3, 7",
        "9, 4, 5, 6, 7",
    ]
    mark = re.search(r"\*MATERIAL, NAME=M([0-9A-F]{32})$", text, re.MULTILINE)
    assert mark is not None
    unmarked = text.replace(mark.group(1), MARK_PLACEHOLDER)
    assert hashlib.sha256(unmarked.encode()).hexdigest()[:32].upper() == mark.group(1)
    held = f"HELD_{mark.group(1)}"
    assert lines[lines.index(f"*NSET, NSET={held}") + 1 :][:3] == ["1", "2", "3"]
    assert lines[lines.index(f"*NSET, NSET=LOAD2_{mark.group(1)}") + 1 :][:3] == ["4", "5", "6"]
    assert lines[lines.index("*BOUNDARY") + 1] == f"{held}, 1, 3, 0"
    assert lines[lines.index("*ELASTIC") + 1] == "2.000000000000e+03, 3.500000000000e-01"
    assert _cloads(text) == {(node, 3): pytest.approx(-10 / 3, rel=1e-12) for node in (4, 5, 6)}


SECOND_ORDER = {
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


def test_a_flat_second_order_face_puts_its_share_on_its_mid_side_nodes_and_the_deck_writes_ccx_s_node_order() -> (
    None
):
    """A gmsh tetrahedron of order 2 has its mid-side nodes on edges (0 1) (1 2) (2 0) (3 0) (3 2) (3 1); ccx's C3D10
    wants the last two the other way round. A uniform traction on a flat 6-node triangle loads only its mid-side
    nodes."""
    mesh = parse(Mesh(SECOND_ORDER, [[11, *SECOND_ORDER]], 11, {1: ([2], [[1, 1, 2, 3, 5, 6, 7]])}).text())
    volume = Volume(11, {11: tuple(SECOND_ORDER)})
    faces = group_faces(mesh, face_index(volume), 2)
    assert [(face.element, face.corners, face.mids) for face in faces] == [(11, (1, 2, 3), (5, 6, 7))]
    spread = shares(faces, mesh.nodes)
    assert spread == {node: pytest.approx(1 / 3, rel=1e-12) for node in (5, 6, 7)}
    text = deck(mesh, volume, {"eMpa": 1.0, "nu": 0.3}, [1, 2, 3], []).text
    lines = text.splitlines()
    assert lines[lines.index("*ELEMENT, TYPE=C3D10, ELSET=EALL") + 1] == "11, 1, 2, 3, 4, 5, 6, 7, 8, 10, 9"


@pytest.mark.parametrize(
    ("elements", "triangle", "message"),
    [
        (
            [[1, 1, 2, 3, 4], [2, 1, 2, 3, 5]],
            [9, 1, 2, 3],
            "the mesh's triangle 9 of group 2 is a face inside the volume",
        ),
        ([[1, 1, 2, 3, 4]], [9, 1, 2, 5], "the mesh's triangle 9 of group 2 is a face of no volume element"),
    ],
    ids=["inside", "of-no-element"],
)
def test_a_group_triangle_that_isn_t_one_element_s_face_on_the_boundary_is_refused(
    elements: list[list[int]], triangle: list[int], message: str
) -> None:
    nodes = {n: (float(n), float(n * n), float(n**3)) for n in range(1, 6)}
    mesh = parse(Mesh(nodes, elements, 4, {1: ([2], [triangle])}).text())
    volume = Volume(4, {row[0]: tuple(row[1:]) for row in elements})
    with pytest.raises(DeckError) as raised:
        group_faces(mesh, face_index(volume), 2)
    assert str(raised.value).startswith(message)


def map_of(mesh: Mesh, groups: list[dict[str, Any]]) -> dict[str, Any]:
    return {"meshSha256": hashlib.sha256(mesh.text()).hexdigest(), "groups": groups}


def _written(folder: Path, mesh: Mesh, groups: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """A ``SolverSolveInput`` of ``mesh`` and a map of ``groups`` written in ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    return solve_input(folder, mesh_bytes=mesh.text(), group_map=map_of(mesh, groups), **fields)


TWO_TETRAHEDRA = Mesh(
    nodes={
        1: (0.0, 0.0, 0.0),
        2: (10.0, 0.0, 0.0),
        3: (0.0, 10.0, 0.0),
        4: (0.0, 0.0, 10.0),
        5: (10.0, 10.0, 10.0),
    },
    elements=[[10, 1, 2, 3, 4], [11, 2, 3, 4, 5]],
    surfaces={1: ([2], [[1, 1, 2, 4], [2, 1, 3, 4]]), 2: ([1], [[3, 2, 4, 5]])},
)
"""ABCD (element 10) and BCDE (element 11) share BCD. The load's faces are ABD and ACD only, and the held face BDE.
ABC is a face of element 10 on the boundary whose corners are all nodes of the load's group, but not one of its."""


def test_a_group_s_faces_are_its_own_triangles_never_every_face_its_nodes_span(tmp_path: Path) -> None:
    groups = [group(1, "held", [2, 4, 5], [11]), group(2, "loaded", [1, 2, 3, 4], [10])]
    problem = prepare(
        _written(tmp_path, TWO_TETRAHEDRA, groups, forces=[{"group": 2, "forceN": [0, 0, -6]}], excludeMm=2)
    )
    # ABD and ACD, 50 mm² each: a third of each one's half at each of its corners.
    assert _cloads(problem.text) == {
        (1, 3): pytest.approx(-2.0),
        (2, 3): pytest.approx(-1.0),
        (3, 3): pytest.approx(-1.0),
        (4, 3): pytest.approx(-2.0),
    }
    inside_abc = (3.0, 3.0, 0.0)
    assert not problem.zone.holds(inside_abc), "3 mm from ABD and ACD, past the 2 mm zone"
    assert problem.zone.holds((3.0, 1.9, 1.0))


CURVED = {
    1: (0.0, 0.0, 0.0),
    2: (1.0, 0.0, 0.5),
    3: (0.0, 1.0, 0.0),
    4: (0.3, 0.3, -1.0),
    5: (0.5, 0.0, 0.125),
    6: (0.5, 0.5, 0.125),
    7: (0.0, 0.5, 0.0),
    8: (0.15, 0.15, -0.5),
    9: (0.15, 0.65, -0.5),
    10: (0.65, 0.15, -0.25),
}
"""One second-order tetrahedron whose face ABC (nodes 1, 2, 3 and mid-side nodes 5, 6, 7) is the patch x = u, y = v,
z = u²/2 over u, v ≥ 0, u + v ≤ 1, loaded, and whose face ACD (1, 3, 4 and 7, 9, 8) is held. Node 10, the mid-side
node of DB, is the one node far from both."""
CURVED_MESH = Mesh(
    CURVED, [[11, *CURVED]], 11, {1: ([2], [[1, 1, 2, 3, 5, 6, 7]]), 2: ([1], [[2, 1, 3, 4, 7, 9, 8]])}
)
CURVED_GROUPS = [group(1, "held", [1, 3, 4, 7, 8, 9], [11]), group(2, "loaded", [1, 2, 3, 5, 6, 7], [11])]


def _patch_integrals(steps: int = 300) -> dict[int, float]:
    """The integral of each of the patch's six shape functions times its surface Jacobian, √(1 + u²), by the
    centroid rule on ``steps``² small triangles, over their sum."""
    sums: dict[int, float] = dict.fromkeys((1, 2, 3, 5, 6, 7), 0.0)
    h = 1 / steps
    for i in range(steps):
        for j in range(steps - i):
            cells = [((i + 1 / 3) * h, (j + 1 / 3) * h)]
            if i + j < steps - 1:
                cells.append(((i + 2 / 3) * h, (j + 2 / 3) * h))
            for u, v in cells:
                w = 1 - u - v
                jacobian = math.sqrt(1 + u * u) * h * h / 2
                for node, value in {
                    1: w * (2 * w - 1),
                    2: u * (2 * u - 1),
                    3: v * (2 * v - 1),
                    5: 4 * w * u,
                    6: 4 * u * v,
                    7: 4 * v * w,
                }.items():
                    sums[node] += value * jacobian
    total = sum(sums.values())
    return {node: value / total for node, value in sums.items()}


def test_a_curved_second_order_face_gets_its_consistent_nodal_loads_and_keeps_its_mid_side_nodes_in_its_zone(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    request = _written(work / "prepared", CURVED_MESH, CURVED_GROUPS, excludeMm=0.05)
    problem = prepare(request)
    expected = _patch_integrals()
    [load] = problem.loads
    assert set(load.shares) == set(expected)
    for node, share in load.shares.items():
        assert share == pytest.approx(expected[node], abs=1e-5), node
    assert problem.zone.holds(CURVED[5])
    stress = {str(n): [1.0, 0, 0, 0, 0, 0] for n in CURVED} | {
        "5": [100.0, 0, 0, 0, 0, 0],
        "10": [4.0, 0, 0, 0, 0, 0],
    }
    ccx_stand_in(path, stress=stress, displacement={}, totals="balanced")
    result = call_solve(
        kit, work, mesh_bytes=CURVED_MESH.text(), group_map=map_of(CURVED_MESH, CURVED_GROUPS), excludeMm=0.05
    )
    output = result["result"]["output"]
    assert "code" not in output, result["result"]["coverage"]
    assert output["nodesOutsideZone"] == 1
    assert output["maxVonMisesMpa"] == 4.0


def _midpoint(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2)


ON_THE_CHORD = (0.125, 0.25, -0.015625)
"""A point of the first strip's flat triangles on the patch z = -u²/2, the chord z = -u/8, but more than 2 µm from
the patch itself: within 2 µm of it in x, the patch is over 7.5 µm away in z."""
INNER = {11: ON_THE_CHORD, 12: (0.2, 0.3, -0.3), 13: (0.15, 0.4, -0.3), 14: (0.25, 0.35, -0.2)}
INNER_MIDS = {15: (11, 12), 16: (12, 13), 17: (13, 11), 18: (14, 11), 19: (14, 13), 20: (14, 12)}
BULGING = {
    1: (0.0, 0.0, 0.0),
    2: (1.0, 0.0, -0.5),
    3: (0.0, 1.0, 0.0),
    4: (0.3, 0.3, -1.0),
    5: (0.5, 0.0, -0.125),
    6: (0.5, 0.5, -0.125),
    7: (0.0, 0.5, 0.0),
    8: (0.15, 0.15, -0.5),
    9: (0.15, 0.65, -0.5),
    10: (0.65, 0.15, -0.75),
    **INNER,
    **{node: _midpoint(INNER[a], INNER[b]) for node, (a, b) in INNER_MIDS.items()},
}
"""``CURVED`` with its patch bent the other way, z = -u²/2, so that its flat triangles lie inside the volume, and a
second tetrahedron, element 12, inside the first, whose corner node 11 is ``ON_THE_CHORD``, 0.11 mm from the held
face."""
BULGING_MESH = Mesh(
    BULGING,
    [[11, *range(1, 11)], [12, *range(11, 21)]],
    11,
    {1: ([2], [[1, 1, 2, 3, 5, 6, 7]]), 2: ([1], [[2, 1, 3, 4, 7, 9, 8]])},
)


def test_a_node_on_a_curved_face_s_flat_triangles_but_outside_the_zone_of_its_surface_has_its_stress_read(
    setup: tuple[Kit, Path, Path],
) -> None:
    """The review's patch: with a 2 µm zone, node 11 lies on the flat triangles that stand for the loaded face, but
    farther than 2 µm from the face, so its 100 MPa is the peak. The other nodes outside the zone, node 10 and the
    rest of element 12, carry at most 4 MPa."""
    kit, work, path = setup
    stress = {str(n): [1.0, 0, 0, 0, 0, 0] for n in BULGING} | {
        "10": [4.0, 0, 0, 0, 0, 0],
        "11": [100.0, 0, 0, 0, 0, 0],
    }
    ccx_stand_in(path, stress=stress, displacement={}, totals="balanced")
    groups = map_of(BULGING_MESH, CURVED_GROUPS)
    result = call_solve(kit, work, mesh_bytes=BULGING_MESH.text(), group_map=groups, excludeMm=0.002)
    output = result["result"]["output"]
    assert "code" not in output, result["result"]["coverage"]
    assert output["maxVonMisesMpa"] == 100.0
    assert output["nodesOutsideZone"] == 11


def test_a_solver_that_drops_the_load_is_unknown_with_fea_load_mismatch_and_neither_value(
    setup: tuple[Kit, Path, Path],
) -> None:
    """The reference's dropped load (``test_fea_static.py``, a zero result under a nonzero load): ccx never saw the
    ``*CLOAD`` lines, so nothing moves and the totals are zero."""
    kit, work, path = setup
    zero = {node: [0.0, 0.0, 0.0] for node in map(str, BEAM.nodes)}
    ccx_stand_in(path, displacement=zero, totals={"HELD": [0.0, 0.0, 0.0], "LOAD2": [0.0, 0.0, 0.0]})
    result = call_solve(kit, work)["result"]
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "fea.load_mismatch: ccx's resultant at group 2's nodes is zero, under its force [0.0, 0.0, -10.0] N",
    }
    output = result["output"]
    assert output["code"] == "fea.load_mismatch"
    assert output["forces"][0]["resultantN"] == [0.0, 0.0, 0.0]
    assert output["reactionN"] == [0.0, 0.0, 0.0]
    assert "maxDisplacementMm" not in output
    assert "maxVonMisesMpa" not in output


THREE_TETRAHEDRA = Mesh(
    nodes={**BEAM.nodes, 11: (50.0, 50.0, -5.0), 12: (60.0, 50.0, -5.0), 13: (50.0, 60.0, -5.0)},
    elements=[*BEAM.elements, [10, 11, 12, 13, 7]],
    surfaces={**BEAM.surfaces, 3: ([3], [[3, 11, 12, 13]])},
)
"""``BEAM`` and a third tetrahedron, element 10, whose face 11 12 13 is loaded group 3, sharing no node with group 2's."""


@pytest.mark.parametrize(
    ("small", "why"),
    [
        (
            5e-7,
            "group 3's force, [0.0, 0.0, -5e-07] N, is too small beside the loads its nodes share for ccx's total to "
            "check it",
        ),
        (1e-4, "ccx's resultant at group 3's nodes is zero, under its force [0.0, 0.0, -0.0001] N"),
    ],
    ids=["too-small-to-check", "checked"],
)
def test_a_second_force_ccx_dropped_whole_is_a_load_mismatch_however_small_it_is(
    setup: tuple[Kit, Path, Path], small: float, why: str
) -> None:
    """The review's case: 10 N on group 2 and 5e-7 N on group 3, and a ccx whose totals hold the 10 N alone."""
    kit, work, path = setup
    groups = [*GROUP_MAP["groups"], group(3, "loaded", [11, 12, 13], [10])]
    forces = [{"group": 2, "forceN": [0, 0, -10]}, {"group": 3, "forceN": [0, 0, -small]}]
    totals = {"HELD": [0.0, 0.0, 10.0], "LOAD2": [0.0, 0.0, -10.0], "LOAD3": [0.0, 0.0, 0.0]}
    log, _ = ccx_stand_in(path, totals=totals)
    mesh = THREE_TETRAHEDRA
    result = call_solve(kit, work, mesh_bytes=mesh.text(), group_map=map_of(mesh, groups), forces=forces)[
        "result"
    ]
    assert solves(log) == [["-i", "job"]]
    assert result["coverage"]["reason"] == f"fea.load_mismatch: {why}"
    output = result["output"]
    assert output["code"] == "fea.load_mismatch"
    assert "maxDisplacementMm" not in output
    assert "maxVonMisesMpa" not in output


def test_a_reaction_that_doesn_t_balance_the_force_within_a_tenth_of_a_percent_is_fea_load_mismatch(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path, totals={"HELD": [0.0, 0.0, 9.98], "LOAD2": [0.0, 0.0, -10.0]})
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["reason"] == (
        "fea.load_mismatch: ccx's reaction at the held nodes, [0.0, 0.0, 9.98] N, doesn't balance the deck's loads "
        "off them, [0.0, 0.0, -10.0] N, within 0.1%"
    )
    assert "maxDisplacementMm" not in result["output"]


SHARED_EDGE = Mesh(
    nodes=BEAM.nodes,
    elements=BEAM.elements,
    surfaces={**BEAM.surfaces, 3: ([3], [[3, 4, 5, 7]]), 4: ([4], [[4, 1, 2, 7]])},
)
"""``BEAM`` with two more loaded faces: group 3, the face 4 5 7 of element 9, which shares the edge 4 5 with group 2's
face, and group 4, the face 1 2 7 of element 8, which shares the edge 1 2 with the held face."""


def test_faces_that_share_nodes_with_another_load_or_the_support_are_checked_against_the_deck_s_summed_loads(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    groups = [*GROUP_MAP["groups"], group(3, "loaded", [4, 5, 7], [9]), group(4, "loaded", [1, 2, 7], [8])]
    forces = [
        {"group": 2, "forceN": [0, 0, -10]},
        {"group": 3, "forceN": [0, 6, 0]},
        {"group": 4, "forceN": [3, 0, 0]},
    ]
    ccx_stand_in(path, totals="balanced")
    mesh = SHARED_EDGE
    result = call_solve(kit, work, mesh_bytes=mesh.text(), group_map=map_of(mesh, groups), forces=forces)
    output = result["result"]["output"]
    assert "code" not in output, result["result"]["coverage"]
    two, three, four = output["forces"]
    # Nodes 4 and 5 carry a third of each of groups 2 and 3; node 7, a third of each of groups 3 and 4, isn't in
    # group 2; nodes 1 and 2 of group 4 are held.
    assert two["expectedN"] == pytest.approx([0.0, 4.0, -10.0])
    assert three["expectedN"] == pytest.approx([1.0, 6.0, -20 / 3])
    assert four["expectedN"] == pytest.approx([1.0, 2.0, 0.0])
    for check in (two, three, four):
        assert check["resultantN"] == pytest.approx(check["expectedN"], rel=1e-6, abs=1e-6)
    assert output["reactionN"] == pytest.approx([-1.0, -6.0, 10.0], rel=1e-6)
    assert output["maxDisplacementMm"] == 2.0


@pytest.mark.parametrize(
    ("small", "drop", "why"),
    [
        (
            1e-4,
            [2],
            "group 3's force, [0.0, 0.0001, 0.0] N, is too small beside the loads its nodes share for ccx's total to "
            "check it",
        ),
        (
            0.005,
            [2],
            "ccx's resultant at group 3's nodes, [0.0, 0.0, -6.66667] N, less the other forces' loads there, "
            "[0.0, 0.0, -6.66667] N, is not its own force's load there, [0.0, 0.005, 0.0] N, within 0.1%",
        ),
        (0.005, [], None),
    ],
    ids=["dropped-past-the-printed-digits", "dropped", "kept"],
)
def test_a_small_force_on_an_edge_a_large_one_shares_is_checked_on_its_own(
    setup: tuple[Kit, Path, Path], small: float, drop: list[int], why: str | None
) -> None:
    """The review's case: 10 N down on group 2 and a small force along Y on group 3, whose face shares the edge 4 5
    with group 2's, so a third of each of the 10 N's shares lands on group 3's nodes. A ccx that drops the Y loads
    is a mismatch: 0.1 % of the deck's loads at group 3's nodes, 6.7 mN, exceeds the whole small force, but 0.1 % of
    that force alone doesn't. At 0.1 mN, its 0.1 % is below the last of ccx's seven printed digits of the 6.7 N total,
    so ccx can't show it was taken, whether it was or not. At 5 mN, kept, it checks."""
    kit, work, path = setup
    groups = [*GROUP_MAP["groups"], group(3, "loaded", [4, 5, 7], [9])]
    forces = [{"group": 2, "forceN": [0, 0, -10]}, {"group": 3, "forceN": [0, small, 0]}]
    ccx_stand_in(path, totals="balanced", drop=drop)
    mesh = SHARED_EDGE
    result = call_solve(kit, work, mesh_bytes=mesh.text(), group_map=map_of(mesh, groups), forces=forces)[
        "result"
    ]
    output = result["output"]
    if why is None:
        assert "code" not in output, result["coverage"]
        assert output["maxDisplacementMm"] == 2.0
        return
    assert result["coverage"]["reason"] == f"fea.load_mismatch: {why}"
    assert output["code"] == "fea.load_mismatch"
    assert "maxDisplacementMm" not in output
    assert "maxVonMisesMpa" not in output


def _balance(force: tuple[float, float, float], printed: tuple[float, float, float]) -> Balance:
    target = Target(2, force, "LOAD2", force, force, (0.0, 0.0, 0.0), math.dist(force, (0, 0, 0)))
    return Balance([target], "HELD", printed, 25_000.0)


@pytest.mark.parametrize(
    ("displacement", "stress"),
    [(0.0, 0.0), (0.002, 0.0), (0.0, 41.0)],
    ids=["nothing", "no-stress", "no-displacement"],
)
def test_a_zero_displacement_or_stress_under_a_nonzero_force_is_a_load_mismatch(
    displacement: float, stress: float
) -> None:
    """The reference's zero-result cases (``test_fea_static.py``, ``LoadApplication``), with loads that balance."""
    balance = _balance((0.0, 0.0, -25_000.0), (0.0, 0.0, 25_000.0))
    printed = {"HELD": (0.0, 0.0, 25_000.0), "LOAD2": (0.0, 0.0, -25_000.0)}
    assert load_mismatch(balance, printed, displacement, stress) == (
        "the forces, 25000 N in all, left every displacement or every stress at zero"
    )


def test_a_moving_result_or_a_case_with_no_force_is_no_load_mismatch() -> None:
    balance = _balance((0.0, 0.0, -25_000.0), (0.0, 0.0, 25_000.0))
    printed = {"HELD": (0.0, 0.0, 25_000.0), "LOAD2": (0.0, 0.0, -25_000.0)}
    assert load_mismatch(balance, printed, 0.0065, 41.0) is None
    nothing = (0.0, 0.0, 0.0)
    still = Balance([Target(2, nothing, "LOAD2", nothing, nothing, nothing, 0.0)], "HELD", nothing, 0.0)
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


def test_with_no_ccx_the_solve_is_unknown_with_fea_solver_missing(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, _ = setup
    result = call_solve(kit, work)["result"]
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith(
        "fea.solver_missing: no CalculiX (ccx) in a FreeCAD install"
    )
    assert result.get("output") is None


def _groups(*changed: dict[str, Any]) -> dict[str, Any]:
    return {"meshSha256": DIGEST, "groups": list(changed)}


HELD, LOADED = GROUP_MAP["groups"]
DUPLICATE_KEY = (
    f'{{"meshSha256": "{DIGEST}", "groups": [{{"id": 1, "role": "held", "feature": "feature_1", '
    f'"nodes": [4, 5, 6], "nodes": [1, 2, 3], "elements": [8]}}, {json.dumps(LOADED)}]}}'
)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"mesh_bytes": MESH + b"\n", "digest": DIGEST}, "the mesh's sha256 is not the input's meshSha256"),
        (
            {"group_map": {**GROUP_MAP, "meshSha256": "0" * 64}},
            "the group map is of another mesh: its meshSha256 is not the input's",
        ),
        (
            {"group_map": _groups({**HELD, "nodes": [1, 2, 3, 99]}, LOADED)},
            "the group map's group 1 names a node or element the mesh lacks",
        ),
        (
            {"group_map": _groups(HELD, LOADED, {**HELD, "nodes": [4, 5, 6], "elements": [9]})},
            "the group map holds group 1 twice",
        ),
        ({"map_text": DUPLICATE_KEY}, "the group map names the key 'nodes' twice in one object"),
        (
            {"group_map": _groups({**HELD, "nodes": [], "elements": []}, LOADED)},
            "the group map's held group 1 holds no node",
        ),
        (
            {"group_map": _groups(HELD, {**LOADED, "nodes": [4, 5, 6, 7]})},
            "the group map's group 2 doesn't hold the nodes and elements of the mesh's faces of that group",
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
        "group-twice",
        "key-twice",
        "held-holds-no-node",
        "map-not-the-mesh-s-faces",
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


IDENTITY = "e00a75f7872007aaa05f8a60fa9b07af2e3e2af85be95704b6b2bed1fcf6cb37"
"""The protocol's ``solvedSha256`` of a solve on a mesh and a group map whose digests are ``11…`` and ``22…``, with
2000 MPa and 0.35, group 1 held, (0, -0, -10) N on group 2 and a 5 mm zone; the core's suite holds the same value."""


@pytest.mark.parametrize(
    "fields",
    [
        {"map_text": json.dumps(GROUP_MAP, indent=1)},
        {"material": {"eMpa": 2100, "nu": 0.35}},
        {"forces": [{"group": 2, "forceN": [0, 0, -11]}]},
        {"excludeMm": 21},
    ],
    ids=["group-map-bytes", "material", "force", "zone"],
)
def test_a_solve_s_identity_is_the_protocol_s_digest_of_what_it_read_and_changes_with_each_input(
    tmp_path: Path, fields: dict[str, Any]
) -> None:
    force = [{"group": 2, "forceN": [0, -0.0, -10]}]
    assert solved_sha256("11" * 32, "22" * 32, {"eMpa": 2000, "nu": 0.35}, [1], force, 5) == IDENTITY
    (tmp_path / "base").mkdir()
    (tmp_path / "other").mkdir()
    base = prepare(solve_input(tmp_path / "base"))
    other = prepare(solve_input(tmp_path / "other", **fields))
    assert base.solved_sha256 != other.solved_sha256


def test_a_loaded_group_whose_every_node_is_held_is_refused(tmp_path: Path) -> None:
    mesh = Mesh(BEAM.nodes, BEAM.elements, 4, {1: ([1, 2], [[1, 1, 2, 3]])})
    groups = [group(1, "held", [1, 2, 3], [8]), group(2, "loaded", [1, 2, 3], [8])]
    with pytest.raises(InputError) as raised:
        prepare(_written(tmp_path, mesh, groups))
    assert str(raised.value) == "every node of loaded group 2 is held, so its force never reaches the part"


def test_a_node_within_the_zone_s_distance_of_a_triangle_is_in_it_and_one_past_it_is_not() -> None:
    triangle = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    zone = Zone([(triangle, 0.0)], 5.0)
    assert zone.holds((2.0, 2.0, 4.999))
    assert not zone.holds((2.0, 2.0, 5.001))
    assert zone.holds((-2.999, -4.0, 0.0))
    assert not zone.holds((-3.0, -4.0, 0.1))
    assert distance_squared((10.0, 10.0, 0.0), *triangle) == pytest.approx(50.0)
    assert math.isclose(distance_squared((1.0, 1.0, -2.0), *triangle), 4.0)


def test_a_zone_far_smaller_than_its_triangles_is_built_from_the_triangles_alone() -> None:
    """The zone's index is sized by its triangles, not by how many zone widths they span: a 1 µm zone round
    100 mm triangles holds its points as a wide one does."""
    triangles = [
        ((0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (0.0, 100.0, 0.0)),
        ((0.0, 0.0, 0.0), (0.0, 0.0, 100.0), (0.0, 100.0, 0.0)),
    ]
    zone = Zone([(triangle, 0.0) for triangle in triangles], 1e-3)
    assert zone.holds((30.0, 30.0, 0.0009))
    assert not zone.holds((30.0, 30.0, 0.0011))
    assert zone.holds((0.0009, 50.0, 50.0))
    assert not zone.holds((50.0, 50.0, 0.5))


def test_an_outer_zone_widens_each_triangle_by_its_bound_where_a_zone_narrows_it() -> None:
    """A band is never smaller than the true one: a triangle whose bound is 0.5 mm holds a point 5.4 mm off it in a
    5 mm outer zone, and not in a 5 mm zone, and a point 5.6 mm off it in neither."""
    triangle = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    outer, inner = Zone([(triangle, 0.5)], 5.0, outer=True), Zone([(triangle, 0.5)], 5.0)
    assert outer.holds((2.0, 2.0, 5.4))
    assert not inner.holds((2.0, 2.0, 5.4))
    assert inner.holds((2.0, 2.0, 4.4))
    assert not outer.holds((2.0, 2.0, 5.6))


def test_a_peak_s_clearance_is_its_distance_to_the_nearest_triangle_less_that_triangle_s_bound() -> None:
    """The clearance never exceeds the true distance to the surface: a flat triangle 3 mm away gives 3, and one
    whose bound is 0.5 mm, 2 mm away, gives 1.5, the nearer of the two."""
    flat = ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    curved = ((0.0, 0.0, 5.0), (10.0, 0.0, 5.0), (0.0, 10.0, 5.0))
    assert Zone([(flat, 0.0)], 1.0).clearance((1.0, 1.0, 3.0)) == 3.0
    assert Zone([(flat, 0.0), (curved, 0.5)], 1.0).clearance((1.0, 1.0, 3.0)) == 1.5
    assert Zone([(flat, 0.0)], 1.0).clearance((1.0, 1.0, 0.0)) == 0.0
