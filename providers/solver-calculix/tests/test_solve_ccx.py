# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/solve`` with a real gmsh and ccx on the fea-beam's BEAM-0001, against the analytic cases (design-v8.7
§6 Static analysis, §14; M3.16, OA-19).

The beam is 100 × 10 × 10 mm, E = 2000 MPa, nu = 0.35, held at x = 0. ``fea-beam`` puts 10 N down on the x = 100
end: Euler-Bernoulli's tip deflection is F·L³/(3·E·I) = 2.0 mm, with I = 10⁴/12 mm⁴, and the bending stress 20 mm from
the held end is F·80·5/I = 4.8 MPa. ``fea-bar`` is the same beam with its 10 N along the axis: it extends F·L/(E·A) =
0.005 mm. Each is meshed with second-order tetrahedra at the finest of the beam's five levels (``LEVELS_MM``) by
``solver/mesh`` and solved by ``solver/solve`` in one provider, as the analysis will call them.

The cases need a gmsh and a ccx of an accepted version, which the provider's own lookup finds in a managed FreeCAD
install or on ``PATH``; a host with neither skips them, as the pull request's runners do. With
``BENCHHAND_TEST_GMSH_FROM_FREECAD=1``, as ``freecad-qualification.yml`` sets it, they take only the managed install's
tools and fail without them. Written justification for the time (docs/testing.md): each finest-level solve takes about
50 s on one thread, nearly all of it ccx factorising 225,000 unknowns, and the analytic tolerances hold only at that
level, so the cases run where a real ccx is, in ``freecad-qualification.yml`` and on a developer's machine, never on a
pull request.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.catalogue import CCX, GMSH
from benchhand_solver_calculix.locate import Place, locate
from conftest import LEVELS_MM, mesh_input, provider_kit, stand_in

BUNDLE_ONLY = "BENCHHAND_TEST_GMSH_FROM_FREECAD"
TIP_DEFLECTION_MM = 2.0
BAR_EXTENSION_MM = 0.005
STRESS_20_MM_MPA = 4.8
BEAM = [0.0, 0.0, -10.0]
BAR = [10.0, 0.0, 0.0]


def _real() -> dict[str, Path]:
    found = locate(os.environ, Path.cwd())
    wanted = {Place.freecad} if os.environ.get(BUNDLE_ONLY) == "1" else set(Place)
    return {item.tool.name: item.executable for item in found.found if item.place in wanted}


REAL = _real()
pytestmark = [
    pytest.mark.skipif(
        bool({GMSH.name, CCX.name} - REAL.keys()) and os.environ.get(BUNDLE_ONLY) != "1",
        reason="needs a gmsh and a ccx of a version the provider accepts",
    ),
    pytest.mark.timeout(900),
]


def _kit(folder: Path, path: Path) -> Kit:
    root = folder / "freecad"
    root.mkdir(parents=True)
    return provider_kit(folder, path, root)


def _tools() -> Path:
    """The folder of the real gmsh and ccx, which must be one, as in FreeCAD's bundle."""
    assert {GMSH.name, CCX.name} <= REAL.keys(), (
        f"{BUNDLE_ONLY}=1 and no managed FreeCAD install holds both tools"
    )
    assert REAL[GMSH.name].parent == REAL[CCX.name].parent
    return REAL[GMSH.name].parent


def _call(
    kit: Kit, session: Any, method: str, fields: dict[str, Any] | Callable[[str], dict[str, Any]]
) -> dict[str, Any]:
    params = kit.hook_params(session, method)
    params["input"] = fields(params["outDir"]) if callable(fields) else fields
    return kit.checked_call(session, method, params).message["result"]


def solve_input(out_dir: Path, force: list[float], exclude_mm: float) -> dict[str, Any]:
    """The ``SolverSolveInput`` of the fea-beam's mesh in ``out_dir``: the fixed end held, ``force`` on the loaded."""
    mesh = out_dir / "beam.msh"
    return {
        "mesh": str(mesh),
        "meshSha256": hashlib.sha256(mesh.read_bytes()).hexdigest(),
        "groupMap": str(out_dir / "beam.groups.json"),
        "material": {"eMpa": 2000, "nu": 0.35},
        "held": [1],
        "forces": [{"group": 2, "forceN": force}],
        "excludeMm": exclude_mm,
    }


def mesh_once(kit: Kit, session: Any, size_mm: float) -> Path:
    """Mesh the fea-beam at ``size_mm`` with second-order tetrahedra; the folder of its mesh and group map."""
    out: list[Path] = []

    def fields(out_dir: str) -> dict[str, Any]:
        out.append(Path(out_dir))
        return mesh_input(out_dir, sizeMm=size_mm, order=2)

    meshed = _call(kit, session, "solver/mesh", fields)
    assert meshed["coverage"]["status"] == "unknown", meshed["coverage"]
    return out[0]


def solves(kit: Kit, size_mm: float, cases: list[tuple[list[float], float]]) -> list[dict[str, Any]]:
    """One provider: the fea-beam meshed at ``size_mm``, then one solve for each force and zone of ``cases``."""
    with kit.ready() as (session, _):
        folder = mesh_once(kit, session, size_mm)
        return [_call(kit, session, "solver/solve", solve_input(folder, *case)) for case in cases]


@pytest.fixture(scope="module")
def finest(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, dict[str, Any]]]:
    """The fea-beam and the fea-bar, each solved once at the finest level with a 20 mm zone."""
    kit = _kit(tmp_path_factory.mktemp("finest"), _tools())
    beam, bar = solves(kit, LEVELS_MM[-1], [(BEAM, 20.0), (BAR, 20.0)])
    yield {"beam": beam, "bar": bar}


def _within(value: float, expected: float, share: float) -> bool:
    return abs(value - expected) <= share * expected


def test_at_the_finest_level_the_fea_beam_s_tip_deflection_lies_within_3_percent_of_euler_bernoulli_s_2_mm(
    finest: dict[str, dict[str, Any]],
) -> None:
    output = finest["beam"]["output"]
    assert "code" not in output
    assert _within(output["maxDisplacementMm"], TIP_DEFLECTION_MM, 0.03), output


def test_at_the_finest_level_the_fea_bar_extends_within_2_percent_of_f_l_over_e_a_0_005_mm(
    finest: dict[str, dict[str, Any]],
) -> None:
    output = finest["bar"]["output"]
    assert "code" not in output
    assert _within(output["maxDisplacementMm"], BAR_EXTENSION_MM, 0.02), output


def test_with_a_20_mm_zone_the_largest_von_mises_stress_lies_within_5_percent_of_the_4_8_mpa_bending_stress(
    finest: dict[str, dict[str, Any]],
) -> None:
    output = finest["beam"]["output"]
    assert _within(output["maxVonMisesMpa"], STRESS_20_MM_MPA, 0.05), output
    assert 0 < output["nodesOutsideZone"] < output["nodes"]


@pytest.mark.parametrize("case", ["beam", "bar"])
def test_the_reaction_and_the_resultant_each_equal_the_applied_10_n_within_a_tenth_of_a_percent(
    finest: dict[str, dict[str, Any]], case: str
) -> None:
    output = finest[case]["output"]
    applied = BEAM if case == "beam" else BAR
    [check] = output["forces"]
    assert check["appliedN"] == applied
    for i in range(3):
        assert abs(output["reactionN"][i] + applied[i]) <= 1e-3 * 10.0, output
        assert abs(check["resultantN"][i] - applied[i]) <= 1e-3 * 10.0, output


DROPPING = """
import os, sys
real = {real!r}
if "-i" in sys.argv:
    path = sys.argv[sys.argv.index("-i") + 1] + ".inp"
    kept, loads = [], False
    for line in open(path, encoding="ascii").read().splitlines():
        if line.upper().startswith("*CLOAD"):
            loads = True
        elif line.startswith("*"):
            loads = False
        elif loads:
            continue
        kept.append(line)
    open(path, "w", encoding="ascii").write("\\n".join(kept) + "\\n")
os.execv(real, [real, *sys.argv[1:]])
"""
"""The reference's dropped load (``test_fea_static.py``, a zero result under a nonzero load): a ccx that removes the
deck's ``*CLOAD`` lines and then runs the real ccx on it."""


def test_a_ccx_that_drops_the_load_is_unknown_with_fea_load_mismatch_and_no_value(tmp_path: Path) -> None:
    tools = _tools()
    kit = _kit(tmp_path / "mesh", tools)
    with kit.ready() as (session, _):
        folder = mesh_once(kit, session, LEVELS_MM[0])
    dropping = tmp_path / "dropping"
    stand_in(dropping, "ccx", DROPPING.format(real=str(REAL[CCX.name])))
    result = solves_on(_kit(tmp_path / "solve", dropping), solve_input(folder, BEAM, 5.0))
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith("fea.load_mismatch: ccx's resultant at group 2's nodes")
    output = result["output"]
    assert output["code"] == "fea.load_mismatch"
    assert "maxDisplacementMm" not in output
    assert "maxVonMisesMpa" not in output


def solves_on(kit: Kit, fields: dict[str, Any]) -> dict[str, Any]:
    with kit.ready() as (session, _):
        return _call(kit, session, "solver/solve", fields)


def test_two_solves_of_one_request_give_identical_numbers(tmp_path: Path) -> None:
    first, second = solves(_kit(tmp_path, _tools()), LEVELS_MM[2], [(BEAM, 5.0), (BEAM, 5.0)])
    assert first["output"] == second["output"]
    assert "maxVonMisesMpa" in first["output"]
