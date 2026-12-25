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
and a developer's machine. Two cases mesh a revised box that the same gmsh writes as a STEP, with the fea-beam's
``features.json`` written for the box before it.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.catalogue import GMSH
from benchhand_solver_calculix.locate import Place, locate
from benchhand_solver_calculix.msh import TETRAHEDRA, parse
from conftest import FEATURES, GROUPS, LEVELS_MM, mesh_input, provider_kit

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


def _revised_box(folder: Path) -> Path:
    """The STEP of a box over x = [0, 110], y = [0, 10], z = [-5, 5], as the real gmsh writes it: the fea-beam saved
    again 10 mm longer and moved 5 mm along y."""
    assert REAL is not None
    script = folder / "revised.geo"
    script.write_text(
        'SetFactory("OpenCASCADE");\nBox(1) = {0, 0, -5, 110, 10, 10};\nSave "revised.step";\n',
        encoding="utf-8",
    )
    environ = {**os.environ, "HOME": str(folder), "TMPDIR": str(folder)}
    subprocess.run(  # noqa: S603 - the gmsh the lookup found, on a script of this test
        [str(REAL), str(script), "-parse_and_exit", "-v", "0"],
        cwd=folder,
        env=environ,
        check=True,
        timeout=60,
    )
    return folder / "revised.step"


def test_a_load_witness_left_from_an_earlier_step_on_a_face_with_another_normal_is_fea_feature_unknown(
    kit: Kit, tmp_path: Path
) -> None:
    """The review's case (PR #1185, round 2): the features.json of the 100 mm beam, with the load end's witness at
    (100, 0, 0) and its +x normal, meshed with a revised box 110 mm long whose side y = 0 now holds that point. The
    witness lies on that one face, whose outward normal there is -y, so it names no face of the feature. The held
    witness, moved to (0, 4, 0), is on the x = 0 end of both boxes."""
    document = json.loads(FEATURES.read_text(encoding="utf-8"))
    [part] = document["parts"].values()
    part["features"]["fixed_end"]["locator"]["patches"][0]["point_mm"] = [0.0, 4.0, 0.0]
    stale = tmp_path / "features.json"
    stale.write_text(json.dumps(document), encoding="utf-8")
    load = part["features"]["load_end"]["locator"]["patches"][0]["point_mm"]
    step = _revised_box(tmp_path)
    [(result, out_dir)] = _calls(kit, [{"sizeMm": LEVELS_MM[0], "features": stale, "step": str(step)}])
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.feature_unknown: feature load_end of the part's features.json resolves to no face of the STEP: "
        f"its witness point {load} lies on one face, whose outward normal there, [0.0, -1.0, 0.0], is 90 degrees "
        "from the feature's normal [1.0, 0.0, 0.0], more than the 0.081 degrees allowed",
    }
    assert result["artifacts"] == []
    assert result.get("output") is None
    assert list(out_dir.iterdir()) == []


def test_the_revised_box_with_both_witnesses_on_its_ends_resolves_each_to_its_end_face(
    kit: Kit, tmp_path: Path
) -> None:
    """The other half of the case above: with the load end's witness moved to the revised box's x = 110 end, both
    witnesses are on one face with their normal, so the same box meshes, and the loaded group is that end."""
    document = json.loads(FEATURES.read_text(encoding="utf-8"))
    [part] = document["parts"].values()
    part["features"]["fixed_end"]["locator"]["patches"][0]["point_mm"] = [0.0, 4.0, 0.0]
    part["features"]["load_end"]["locator"]["patches"][0]["point_mm"] = [110.0, 4.0, 0.0]
    current = tmp_path / "features.json"
    current.write_text(json.dumps(document), encoding="utf-8")
    step = _revised_box(tmp_path)
    [(result, out_dir)] = _calls(kit, [{"sizeMm": LEVELS_MM[0], "features": current, "step": str(step)}])
    assert result["coverage"]["status"] == "unknown"
    mesh = parse((out_dir / "beam.msh").read_bytes())
    group_map = json.loads((out_dir / "beam.groups.json").read_text(encoding="utf-8"))
    ends = {"fixed_end": 0.0, "load_end": 110.0}
    for group in group_map["groups"]:
        x = ends[group["feature"]]
        assert set(group["nodes"]) == {tag for tag, point in mesh.nodes.items() if abs(point[0] - x) < 1e-9}


KIRSCH = Path(__file__).resolve().parent / "fixtures" / "fea-kirsch"
"""fea-kirsch's KRS-0001 as the kernel writes it: an 80 x 40 x 2 mm plate with a 10 mm hole through its centre at
x = 40, y = 0. Its third convergence level is its bounding box's diagonal, 89.465 mm, over 20 and twice over 1.5."""
KIRSCH_LEVEL_3_MM = 1.9881


def test_the_kirsch_plate_s_curved_hole_meshes_to_straight_sided_elements_and_the_same_bytes_twice(
    kit: Kit,
) -> None:
    """M3.18: a second-order mesh of a curved face is straight-sided, so each mid-side node of every element is the
    midpoint of its edge, even at the hole, where gmsh's default puts the node on the cylinder. The hole's corner nodes
    lie on it. Two runs of the same request give the same mesh bytes, and so the same digest in each map."""
    fields = {
        "step": str(KIRSCH / "part.step"),
        "features": str(KIRSCH / "features.json"),
        "sizeMm": KIRSCH_LEVEL_3_MM,
        "order": 2,
    }
    (first, first_dir), (second, second_dir) = _calls(kit, [fields, fields])
    assert first["output"] == second["output"]
    digests = [
        hashlib.sha256((folder / "beam.msh").read_bytes()).hexdigest() for folder in (first_dir, second_dir)
    ]
    assert digests[0] == digests[1]
    mesh = parse((first_dir / "beam.msh").read_bytes())
    on_hole = [tag for tag, (x, y, _) in mesh.nodes.items() if abs(math.hypot(x - 40.0, y) - 5.0) < 1e-6]
    assert len(on_hole) > 40
    for block in mesh.of_dim(3):
        for _, *tags in block.rows:
            corners = [mesh.nodes[tag] for tag in tags[:4]]
            midpoints = [
                [(a + b) / 2 for a, b in zip(corners[i], corners[j], strict=True)]
                for i, j in itertools.combinations(range(4), 2)
            ]
            offsets = [min(math.dist(mesh.nodes[tag], each) for each in midpoints) for tag in tags[4:]]
            assert (len(set(tags[4:])), max(offsets) < 1e-9) == (6, True), (tags, offsets)
