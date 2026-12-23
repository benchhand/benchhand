# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/density`` end to end on ``topopt-cantilever`` (design-v8.7 §14, M3.21): real scikit-topt runs in the
provider process, the field read back from its VTU.

Slow by nature: a converged run is about 80 direct solves, 5 to 10 s with numba's start. The whole suite runs only
in the heavy tier (``provider-conformance`` in ci.yml: nightly, release candidates and ``ci:heavy``), never on an
unlabelled pull request. The converged and the stopped runs stay because they are the bead's acceptance: a field
that converges below the uniform design's compliance at its volume target, and a stopped run that keeps its field.
The others stop after a few iterations.

The figures are checked against what the tests work out on their own, never against the provider's code: the
compliance of a uniform design from ``oracle.py``'s own solve, the volume a field keeps from its VTU's cells, the
solid elements from the group map, and the stopping tolerances from the field of the iteration before.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import meshio
import numpy as np
import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_topopt_scikit import run
from conftest import GROUP_MAP, HELD, KEPT, LOADED, MESH, TIP, call, cantilever_input, cell_volumes, result_of
from oracle import uniform_compliance

ELEMENTS = 2304
"""The cantilever's tetrahedra: 24 x 8 x 2 cubes of 5 mm, six each."""
FIELD = "topopt/density.vtu"
E_MPA, NU, PENALTY, E_MIN = 2000.0, 0.35, 3.0, 1e-3
"""The cantilever's material, and SIMP as the README states it: E(rho) = E_min E + (1 - E_min) E rho^3."""


def _field(out_dir: Path) -> Any:
    return meshio.read(out_dir / FIELD)


def _density(out_dir: Path) -> np.ndarray:
    return np.asarray(_field(out_dir).cell_data["density"][0])


def _kept_share(out_dir: Path) -> float:
    """The share of the volume the field keeps, from the VTU's own cells."""
    field = _field(out_dir)
    volumes = cell_volumes(np.asarray(field.points), field.cells_dict["tetra"])
    return float((field.cell_data["density"][0] * volumes).sum() / volumes.sum())


def _uniform(share: float) -> float:
    """The compliance of the cantilever at a uniform density ``share``, by the oracle's own solve."""
    modulus = E_MPA * (E_MIN + (1 - E_MIN) * share**PENALTY)
    return uniform_compliance(MESH, GROUP_MAP, TIP, modulus, NU)


def _solid_cells(out_dir: Path, keep: list[int]) -> np.ndarray:
    """The cells that must stay at density 1, from the VTU and the group map: those with a held or a loaded node,
    and the kept ones. The VTU's points are the mesh's nodes by id, which here run from 1."""
    field = _field(out_dir)
    groups = {group["id"]: group for group in json.loads(GROUP_MAP.read_text(encoding="utf-8"))["groups"]}
    fixed = np.asarray(groups[HELD]["nodes"] + groups[LOADED]["nodes"]) - 1
    cells = field.cells_dict["tetra"]
    touching = np.isin(cells, fixed).any(axis=1)
    kept = np.isin(field.cell_data["element"][0], [e for group in keep for e in groups[group]["elements"]])
    return np.flatnonzero(touching | kept)


def test_the_provider_applies_the_loads_and_supports_the_input_names(kit: Kit) -> None:
    """At a volumeFraction of 1 every element is solid, so the first compliance is the full material's: the
    oracle's solve, with its own forces and supports, gives the same figure."""
    message, _ = call(kit, cantilever_input(volumeFraction=1.0, maxIterations=1))

    compliance = result_of(message)["output"]["compliance"][0]
    assert compliance == pytest.approx(uniform_compliance(MESH, GROUP_MAP, TIP, E_MPA, NU), rel=1e-6)


def test_the_cantilever_converges_below_the_uniform_compliance_at_its_volume_target(kit: Kit) -> None:
    message, out_dir = call(kit, cantilever_input())

    result = result_of(message)
    output = result["output"]
    assert output["converged"] is True
    assert "code" not in output
    assert output["iterations"] <= 200
    assert len(output["compliance"]) == output["iterations"]
    assert output["achievedVolumeFraction"] == pytest.approx(_kept_share(out_dir), abs=1e-9)
    assert 0.4 - 0.01 <= _kept_share(out_dir) <= 0.4 + run.VOLUME_TOLERANCE
    assert output["compliance"][-1] < _uniform(0.4)
    assert output["elements"] == ELEMENTS
    assert output["libraryVersion"] == "0.3.15"
    assert result["coverage"]["status"] == "unknown"


def test_a_converged_run_meets_both_stopping_tolerances_against_the_field_before_it(kit: Kit) -> None:
    """The run is deterministic, so a run stopped one iteration earlier gives the field before the last one."""
    message, out_dir = call(kit, cantilever_input())
    output = result_of(message)["output"]
    last = output["iterations"]
    before_message, before_dir = call(kit, cantilever_input(maxIterations=last - 1))
    before = result_of(before_message)["output"]

    assert (before["converged"], before["code"]) == (False, "topopt.not_converged")
    assert before["compliance"] == output["compliance"][:-1]
    assert float(np.abs(_density(out_dir) - _density(before_dir)).max()) < 0.01
    compliance = output["compliance"]
    assert abs(compliance[-1] - compliance[-2]) < 0.001 * compliance[-1]


@pytest.mark.parametrize("volume_fraction", [0.8, 0.7])
def test_a_one_iteration_field_keeps_no_more_than_the_volume_fraction(
    kit: Kit, volume_fraction: float
) -> None:
    """The first field is the starting design's: a uniform design share projected as it is would keep more than
    the target between 0.5 and 1."""
    message, out_dir = call(kit, cantilever_input(volumeFraction=volume_fraction, maxIterations=1))

    output = result_of(message)["output"]
    assert _kept_share(out_dir) <= volume_fraction + run.VOLUME_TOLERANCE
    assert output["achievedVolumeFraction"] == pytest.approx(_kept_share(out_dir), abs=1e-9)


def test_the_field_is_a_vtu_with_one_density_in_0_to_1_per_element_and_nothing_else_is_written(
    kit: Kit,
) -> None:
    message, out_dir = call(kit, cantilever_input(maxIterations=3))

    result = result_of(message)
    field = _field(out_dir)
    density = field.cell_data["density"][0]
    assert [block.type for block in field.cells] == ["tetra"]
    assert density.shape == (ELEMENTS,)
    assert bool(((density >= 0.0) & (density <= 1.0)).all())
    assert field.cell_data["element"][0].tolist() == meshio_element_ids()
    assert [(a["path"], a["role"]) for a in result["artifacts"]] == [(str(out_dir / FIELD), "density-field")]
    assert sorted(p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()) == [FIELD]


def meshio_element_ids() -> list[int]:
    """The tetrahedra's tags in file order: they follow the triangles of the three groups' faces."""
    triangles = len(meshio.read(MESH).cells_dict["triangle"])
    return list(range(triangles + 1, triangles + 1 + ELEMENTS))


def test_a_run_stopped_at_50_iterations_returns_its_field_with_topopt_not_converged(kit: Kit) -> None:
    message, out_dir = call(kit, cantilever_input(maxIterations=50))

    result = result_of(message)
    output = result["output"]
    assert (output["converged"], output["code"], output["iterations"]) == (False, "topopt.not_converged", 50)
    assert len(output["compliance"]) == 50
    assert result["coverage"]["status"] == "unknown"
    assert _density(out_dir).shape == (ELEMENTS,)
    assert _kept_share(out_dir) <= 0.4 + run.VOLUME_TOLERANCE


def test_two_runs_give_the_same_output_and_the_same_field_bytes(kit: Kit) -> None:
    first, first_dir = call(kit, cantilever_input(maxIterations=5))
    second, second_dir = call(kit, cantilever_input(maxIterations=5))

    assert result_of(first)["output"] == result_of(second)["output"]
    assert (
        hashlib.sha256((first_dir / FIELD).read_bytes()).digest()
        == hashlib.sha256((second_dir / FIELD).read_bytes()).digest()
    )


@pytest.mark.parametrize("keep", [[], [KEPT]], ids=["no keep", "the top pad kept"])
def test_the_held_loaded_and_kept_cells_stay_solid_and_the_rest_are_designed(
    kit: Kit, keep: list[int]
) -> None:
    message, out_dir = call(kit, cantilever_input(keep=keep, maxIterations=3))

    result_of(message)
    density = _density(out_dir)
    solid = _solid_cells(out_dir, keep)
    assert density[solid].tolist() == [1.0] * len(solid)
    assert bool((np.delete(density, solid) < 1.0).all())


def _first_compliance(kit: Kit, cases: list[dict[str, Any]]) -> float:
    message, _ = call(kit, cantilever_input(cases=cases, maxIterations=1))
    return result_of(message)["output"]["compliance"][0]


@pytest.mark.parametrize("force", [[0.0, 0.0, 10.0], [0.0, 0.0, 0.0]])
def test_two_cases_on_the_same_supports_run_as_one_problem_with_their_compliance_averaged(
    kit: Kit, force: list[float]
) -> None:
    """The first field is the same whatever the cases, so the first compliance of both is the mean of each's."""
    other = {"id": "side", "held": TIP["held"], "loads": [{"group": LOADED, "forceN": force}]}

    message, _ = call(kit, cantilever_input(cases=[TIP, other], maxIterations=2))
    both = result_of(message)["output"]

    assert (both["code"], both["iterations"]) == ("topopt.not_converged", 2)
    alone = (_first_compliance(kit, [TIP]), _first_compliance(kit, [other]) if any(force) else 0.0)
    assert both["compliance"][0] == pytest.approx(sum(alone) / 2, rel=1e-9)
