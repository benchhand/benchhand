# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/mesh`` as the host calls it: the provider started by the conformance kit, with a stand-in ``gmsh`` that
writes a mesh of the test's own (design-v8.7 §6 Static analysis; M3.15).

The stand-in prints gmsh's version for ``--version`` and otherwise writes, at the path after ``-o``, the surface mesh
for a ``-2`` run or the volume mesh for a ``-3`` run, so each case decides what gmsh "meshed". The meshes are two
triangles, one on each end plane of the fea-beam (x = 0 and x = 100), and tetrahedra joined to them.
``test_mesh_gmsh.py`` runs the same hook with a real gmsh.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from benchhand_provider.conformance.cases import Kit
from conftest import FEATURES, GROUPS, mesh_input, provider_kit, stand_in

NODES = {
    1: (0.0, -5.0, -5.0),
    2: (0.0, 5.0, -5.0),
    3: (0.0, 0.0, 5.0),
    4: (100.0, -5.0, -5.0),
    5: (100.0, 5.0, -5.0),
    6: (100.0, 0.0, 5.0),
}
"""A triangle on each end plane, each holding its feature's witness point, (0, 0, 0) and (100, 0, 0)."""

type Blocks = list[tuple[int, int, int, list[list[int]]]]


def msh(blocks: Blocks) -> str:
    """A MSH 4.1 ASCII file of ``NODES`` and ``blocks``, each a dimension, an entity, a gmsh type and rows."""
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$Nodes", f"1 {len(NODES)} 1 {len(NODES)}"]
    lines += [f"3 1 0 {len(NODES)}", *map(str, NODES), *(" ".join(map(str, p)) for p in NODES.values())]
    total = sum(len(rows) for *_, rows in blocks)
    lines += ["$EndNodes", "$Elements", f"{len(blocks)} {total} 1 {total}"]
    for dim, entity, kind, rows in blocks:
        lines += [f"{dim} {entity} {kind} {len(rows)}", *(" ".join(map(str, row)) for row in rows)]
    return "\n".join([*lines, "$EndElements", ""])


SURFACE = msh([(2, 1, 2, [[1, 1, 2, 3]]), (2, 2, 2, [[2, 4, 5, 6]])])
VOLUME = msh(
    [(2, 1, 2, [[1, 1, 2, 3]]), (2, 2, 2, [[2, 4, 5, 6]]), (3, 1, 4, [[3, 1, 2, 3, 4], [4, 4, 5, 6, 1]])]
)
"""Two tetrahedra: element 3 has a face on the x = 0 triangle, and element 4 on the x = 100 one."""
VOLUME_WITHOUT_LOAD_FACE = msh([(2, 1, 2, [[1, 1, 2, 3]]), (3, 1, 4, [[3, 1, 2, 3, 4]])])
"""The x = 100 surface holds no triangle, so its faces hold no node."""


def gmsh_writing(path: Path, surface: str, volume: str) -> None:
    """A stand-in gmsh 4.15.0 in ``path`` that writes ``surface`` for a ``-2`` run and ``volume`` otherwise."""
    stand_in(
        path,
        "gmsh",
        f"""
        import sys
        if "--version" in sys.argv:
            sys.stdout.write("4.15.0\\n")
            sys.exit(0)
        out = sys.argv[sys.argv.index("-o") + 1]
        with open(out, "w") as stream:
            stream.write({surface!r} if "-2" in sys.argv else {volume!r})
        """,
    )


def gmsh_refusing(path: Path) -> None:
    """A stand-in gmsh that refuses every mesh as gmsh does a STEP it can't read: an ``Error`` line and exit 1."""
    stand_in(
        path,
        "gmsh",
        """
        import sys
        if "--version" in sys.argv:
            sys.stdout.write("4.15.0\\n")
            sys.exit(0)
        sys.stdout.write("Error   : Could not read file 'part.step'\\n")
        sys.exit(1)
        """,
    )


def call_mesh(kit: Kit, **fields: Any) -> tuple[dict[str, Any], Path]:
    """The result of one ``solver/mesh`` call with ``mesh_input`` and ``fields``, and its ``outDir``."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/mesh")
        params["input"] = mesh_input(params["outDir"], **fields)
        result = kit.checked_call(session, "solver/mesh", params).message["result"]
        return result, Path(params["outDir"])


def kit_with(tmp_path: Path, folders: tuple[Path, Path, Path]) -> Kit:
    path, root, _ = folders
    return provider_kit(tmp_path, path, root)


def test_the_mesh_and_its_group_map_are_returned_and_the_map_records_the_digest_of_the_mesh_bytes(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_writing(folders[0], SURFACE, VOLUME)
    result, out_dir = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"]["status"] == "unknown"
    by_role = {artifact["role"]: artifact for artifact in result["artifacts"]}
    body = (out_dir / "beam.msh").read_bytes()
    assert body == VOLUME.encode()
    assert by_role["mesh"]["sha256"] == hashlib.sha256(body).hexdigest()
    group_map = json.loads((out_dir / "beam.groups.json").read_text(encoding="utf-8"))
    assert group_map == {
        "meshSha256": hashlib.sha256(VOLUME.encode()).hexdigest(),
        "groups": [
            {"id": 1, "role": "held", "feature": "fixed_end", "nodes": [1, 2, 3], "elements": [3]},
            {"id": 2, "role": "loaded", "feature": "load_end", "nodes": [4, 5, 6], "elements": [4]},
        ],
    }
    output = result["output"]
    assert {key: output[key] for key in ("gmshVersion", "order", "nodes", "elements", "groups")} == {
        "gmshVersion": "4.15.0",
        "order": 1,
        "nodes": 6,
        "elements": 2,
        "groups": [{"id": 1, "nodes": 3, "elements": 1}, {"id": 2, "nodes": 3, "elements": 1}],
    }
    assert 0 < output["quality"]["worst"] <= output["quality"]["mean"] <= 1


def test_a_feature_the_features_file_lacks_is_fea_feature_unknown_with_no_output(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_writing(folders[0], SURFACE, VOLUME)
    groups = [*GROUPS, {"id": 3, "role": "keep", "feature": "boss"}]
    result, out_dir = call_mesh(kit_with(tmp_path, folders), groups=groups)
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.feature_unknown: the part's features.json has no feature boss",
    }
    assert result["artifacts"] == []
    assert result.get("output") is None
    assert not (out_dir / "beam.msh").exists()


def test_a_feature_whose_witness_lies_on_no_meshed_face_is_fea_feature_unknown(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_writing(folders[0], SURFACE, VOLUME)
    document = json.loads(FEATURES.read_text(encoding="utf-8"))
    [part] = document["parts"].values()
    part["features"]["load_end"]["locator"]["patches"][0]["point_mm"] = [50.0, 0.0, 0.0]
    moved = tmp_path / "features.json"
    moved.write_text(json.dumps(document), encoding="utf-8")
    result, _ = call_mesh(kit_with(tmp_path, folders), features=moved)
    assert result["coverage"]["status"] == "fail"
    assert result["coverage"]["reason"].startswith(
        "fea.feature_unknown: feature load_end of the part's features.json resolves to no face of the STEP"
    )
    assert result["artifacts"] == []


def test_a_mesh_gmsh_refuses_is_fea_mesh_failed_with_its_error(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_refusing(folders[0])
    result, _ = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.mesh_failed: gmsh refused to mesh the STEP: Error   : Could not read file 'part.step'",
    }
    assert result["artifacts"] == []


def test_a_force_on_a_feature_whose_faces_hold_no_mesh_node_is_fea_load_unapplied(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_writing(folders[0], SURFACE, VOLUME_WITHOUT_LOAD_FACE)
    result, out_dir = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.load_unapplied: the faces of feature load_end, which group 2 loads, hold no node of the mesh",
    }
    assert result["artifacts"] == []
    assert not (out_dir / "beam.msh").exists()
