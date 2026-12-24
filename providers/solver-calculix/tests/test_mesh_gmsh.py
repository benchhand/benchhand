# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/mesh`` with a real gmsh on the fea-beam's BEAM-0001 (design-v8.7 §6 Static analysis, §14; M3.15).

The STEP and ``features.json`` are what the kernel writes for ``tests/fixtures/fea-beam`` (``fixtures/fea-beam``).
The five sizes are the convergence levels of that beam: its bounding box's diagonal, 100.995 mm, over 20 at level 1,
then each level's size over 1.5 (``solver/analysis``, ``AnalysisLevel``). The cases need a gmsh of an accepted version,
which the provider's own lookup finds in a managed FreeCAD install or on this process's ``PATH``; a host with none
skips them, as the pull request's runners do. ``freecad-qualification.yml`` sets ``BENCHHAND_TEST_GMSH_FROM_FREECAD``
so that they take only the managed install's gmsh and fail without it. They take about 15 s, nearly all of it gmsh
meshing the five levels and the finest level twice, so they run where a real gmsh is: ``freecad-qualification.yml``
and a developer's machine.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.catalogue import GMSH
from benchhand_solver_calculix.locate import Place, locate
from benchhand_solver_calculix.msh import TETRAHEDRA, parse
from conftest import FEATURES, GROUPS, mesh_input, provider_kit

LEVELS_MM = (5.0498, 3.3665, 2.2443, 1.4962, 0.9975)


BUNDLE_ONLY = "BENCHHAND_TEST_GMSH_FROM_FREECAD"
"""Set to 1, as ``freecad-qualification.yml`` does, the cases take only the gmsh of a managed FreeCAD install, and
fail rather than skip without it: a gmsh on ``PATH`` is no evidence of the bundle's."""


def _real_gmsh() -> Path | None:
    found = locate(os.environ, Path.cwd())
    wanted = {Place.freecad} if os.environ.get(BUNDLE_ONLY) == "1" else set(Place)
    return next((item.executable for item in found.found if item.tool is GMSH and item.place in wanted), None)


REAL = _real_gmsh()
pytestmark = pytest.mark.skipif(
    REAL is None and os.environ.get(BUNDLE_ONLY) != "1",
    reason="needs a gmsh of a version the provider accepts",
)


@pytest.fixture
def kit(tmp_path: Path) -> Kit:
    """The provider with the real gmsh's folder as the whole of ``PATH`` and no FreeCAD install."""
    assert REAL is not None, (
        f"{BUNDLE_ONLY}=1 and no managed FreeCAD install holds a gmsh the provider accepts"
    )
    root = tmp_path / "freecad"
    root.mkdir()
    return provider_kit(tmp_path, REAL.parent, root)


def _calls(kit: Kit, inputs: list[dict[str, Any]]) -> list[tuple[dict[str, Any], Path]]:
    """One provider, one ``solver/mesh`` call for each of ``inputs``: the result and its ``outDir``."""
    done = []
    with kit.ready() as (session, _):
        for fields in inputs:
            params = kit.hook_params(session, "solver/mesh")
            params["input"] = mesh_input(params["outDir"], **fields)
            done.append(
                (kit.checked_call(session, "solver/mesh", params).message["result"], Path(params["outDir"]))
            )
    return done


def test_the_fea_beam_meshes_at_each_of_the_five_levels_and_each_level_has_more_nodes_than_the_last(
    kit: Kit,
) -> None:
    runs = _calls(kit, [{"sizeMm": size, "order": 2} for size in LEVELS_MM])
    assert [result["coverage"]["status"] for result, _ in runs] == ["unknown"] * 5
    nodes = [result["output"]["nodes"] for result, _ in runs]
    assert all(later > earlier for earlier, later in zip(nodes, nodes[1:], strict=False)), nodes
    for result, out_dir in runs:
        assert result["output"]["order"] == 2
        kinds = {block.kind for block in parse((out_dir / "beam.msh").read_bytes()).of_dim(3)}
        assert kinds == {TETRAHEDRA[1]}


def test_fixed_and_the_force_resolve_to_the_two_end_faces_and_each_holds_every_node_of_its_face(
    kit: Kit,
) -> None:
    [(result, out_dir)] = _calls(kit, [{"sizeMm": LEVELS_MM[0], "order": 2}])
    mesh = parse((out_dir / "beam.msh").read_bytes())
    group_map = json.loads((out_dir / "beam.groups.json").read_text(encoding="utf-8"))
    ends = {"fixed_end": 0.0, "load_end": 100.0}
    for group in group_map["groups"]:
        x = ends[group["feature"]]
        on_face = {tag for tag, point in mesh.nodes.items() if abs(point[0] - x) < 1e-9}
        assert set(group["nodes"]) == on_face
        assert group["elements"]
    assert [(group["id"], group["role"]) for group in group_map["groups"]] == [(1, "held"), (2, "loaded")]
    assert [count["nodes"] for count in result["output"]["groups"]] == [
        len(group["nodes"]) for group in group_map["groups"]
    ]


def test_two_runs_give_the_same_counts_groups_and_quality_and_each_map_names_its_mesh_s_digest(
    kit: Kit,
) -> None:
    runs = _calls(kit, [{"sizeMm": LEVELS_MM[-1], "order": 2}] * 2)
    (first, first_dir), (second, second_dir) = runs
    assert first["output"] == second["output"]
    maps = [
        json.loads((folder / "beam.groups.json").read_text(encoding="utf-8"))
        for folder in (first_dir, second_dir)
    ]
    assert maps[0] == maps[1]
    for folder, group_map in zip((first_dir, second_dir), maps, strict=True):
        assert group_map["meshSha256"] == hashlib.sha256((folder / "beam.msh").read_bytes()).hexdigest()
    assert [group["id"] for group in maps[0]["groups"]] == [group["id"] for group in GROUPS]


def test_a_step_gmsh_can_t_read_is_fea_mesh_failed(kit: Kit, tmp_path: Path) -> None:
    broken = tmp_path / "broken.step"
    broken.write_text("ISO-10303-21;\nnot a step\n", encoding="ascii")
    [(result, _)] = _calls(kit, [{"step": str(broken)}])
    assert result["coverage"]["status"] == "fail"
    assert result["coverage"]["reason"].startswith("fea.mesh_failed: gmsh refused to mesh the STEP: Error")
    assert result["artifacts"] == []


@pytest.mark.parametrize(
    ("witness", "where"),
    [([99.5, 0.0, 0.0], "no face"), ([100.0, 5.0, 0.0], "2 faces, an edge or a corner they share,")],
    ids=["off-the-end-face", "on-the-end-face-s-edge"],
)
def test_a_load_witness_off_the_step_or_on_an_edge_is_fea_feature_unknown_with_no_output(
    kit: Kit, tmp_path: Path, witness: list[float], where: str
) -> None:
    """The review's points (PR #1185, round 1), with the load end's normal kept: 0.5 mm inside the end face, which
    the nearest triangle within a quarter of the element size took for it, and on the edge it shares with the side
    at y = 5, which the normal took for the end face. Neither is on exactly one face of the STEP."""
    document = json.loads(FEATURES.read_text(encoding="utf-8"))
    [part] = document["parts"].values()
    part["features"]["load_end"]["locator"]["patches"][0]["point_mm"] = witness
    moved = tmp_path / "features.json"
    moved.write_text(json.dumps(document), encoding="utf-8")
    [(result, out_dir)] = _calls(kit, [{"sizeMm": LEVELS_MM[0], "features": moved}])
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.feature_unknown: feature load_end of the part's features.json resolves to no face of the STEP: "
        f"its witness point {witness} lies on {where} within 1e-06 mm",
    }
    assert result["artifacts"] == []
    assert result.get("output") is None
    assert list(out_dir.iterdir()) == []
