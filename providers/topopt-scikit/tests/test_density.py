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
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import meshio
import numpy as np
import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_topopt_scikit import run
from benchhand_topopt_scikit.groups import held_nodes, problem_of, read_group_map
from benchhand_topopt_scikit.mesh import read_mesh
from conftest import (
    GROUP_MAP,
    KEPT,
    LOADED,
    MESH,
    TIP,
    call,
    cantilever_input,
    result_of,
)

ELEMENTS = 2304
"""The cantilever's tetrahedra: 24 x 8 x 2 cubes of 5 mm, six each."""
FIELD = "topopt/density.vtu"


def _field(out_dir: Path) -> Any:
    return meshio.read(out_dir / FIELD)


def _uniform_compliance(volume_fraction: float) -> float:
    """The compliance of a uniform density of ``volume_fraction`` on the same mesh, load case and material."""
    mesh, digest = read_mesh(str(MESH))
    groups = read_group_map(str(GROUP_MAP), mesh, digest)
    request = cantilever_input()
    model = run.Model(problem_of(request, mesh, groups, held_nodes(request, groups)))
    return model.compliance(np.full(ELEMENTS, volume_fraction))


def test_the_cantilever_converges_below_the_uniform_compliance_at_its_volume_target(kit: Kit) -> None:
    message, out_dir = call(kit, cantilever_input())

    result = result_of(message)
    output = result["output"]
    assert output["converged"] is True
    assert "code" not in output
    assert output["iterations"] <= 200
    assert len(output["compliance"]) == output["iterations"]
    assert abs(output["achievedVolumeFraction"] - 0.4) <= 0.01 * 0.4
    assert output["compliance"][-1] < _uniform_compliance(0.4)
    assert output["elements"] == ELEMENTS
    assert output["libraryVersion"] == "0.3.15"
    assert result["coverage"]["status"] == "unknown"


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
    assert field.cell_data["element"][0].tolist() == read_mesh(str(MESH))[0].element_ids.tolist()
    assert [(a["path"], a["role"]) for a in result["artifacts"]] == [(str(out_dir / FIELD), "density-field")]
    assert sorted(p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()) == [FIELD]


def test_a_run_stopped_at_50_iterations_returns_its_field_with_topopt_not_converged(kit: Kit) -> None:
    message, out_dir = call(kit, cantilever_input(maxIterations=50))

    result = result_of(message)
    output = result["output"]
    assert (output["converged"], output["code"], output["iterations"]) == (False, "topopt.not_converged", 50)
    assert len(output["compliance"]) == 50
    assert result["coverage"]["status"] == "unknown"
    assert _field(out_dir).cell_data["density"][0].shape == (ELEMENTS,)


def test_two_runs_give_the_same_output_and_the_same_field_bytes(kit: Kit) -> None:
    first, first_dir = call(kit, cantilever_input(maxIterations=5))
    second, second_dir = call(kit, cantilever_input(maxIterations=5))

    assert result_of(first)["output"] == result_of(second)["output"]
    assert (
        hashlib.sha256((first_dir / FIELD).read_bytes()).digest()
        == hashlib.sha256((second_dir / FIELD).read_bytes()).digest()
    )


def test_a_kept_group_stays_solid_at_density_1(kit: Kit) -> None:
    message, out_dir = call(kit, cantilever_input(keep=[KEPT], maxIterations=3))

    result_of(message)
    field = _field(out_dir)
    mesh, digest = read_mesh(str(MESH))
    kept = read_group_map(str(GROUP_MAP), mesh, digest)[KEPT].elements
    assert field.cell_data["density"][0][kept].tolist() == [1.0] * 16


@pytest.mark.parametrize("force", [[0.0, 0.0, 10.0], [0.0, 0.0, 0.0]])
def test_two_cases_on_the_same_supports_run_as_one_problem(kit: Kit, force: list[float]) -> None:
    other = {"id": "side", "held": TIP["held"], "loads": [{"group": LOADED, "forceN": force}]}

    message, _ = call(kit, cantilever_input(cases=[TIP, other], maxIterations=2))

    output = result_of(message)["output"]
    assert (output["code"], output["iterations"]) == ("topopt.not_converged", 2)
