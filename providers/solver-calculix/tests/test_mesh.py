# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/mesh`` as the host calls it: the provider started by the conformance kit, with a stand-in ``gmsh`` that
answers the face query for a box and writes a mesh of the test's own (design-v8.7 §6 Static analysis; M3.15).

The stand-in (``gmsh_stand_in``) reads each STEP it is given as the box of the fea-beam, 100 mm long unless the STEP
says ``beam length`` another, so the face query finds the faces the witnesses are on, and each case decides what gmsh
"meshed". The meshes are two triangles, one on each end plane of the beam (x = 0 and x = L), and tetrahedra joined to
them. ``test_mesh_gmsh.py`` runs the same hook with a real gmsh.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from conftest import FEATURES, GROUPS, STEP, mesh_input, provider_kit, stand_in

TESTS = Path(__file__).resolve().parent
NODES = {
    1: ("0.0", "-5.0", "-5.0"),
    2: ("0.0", "5.0", "-5.0"),
    3: ("0.0", "0.0", "5.0"),
    4: ("{L}", "-5.0", "-5.0"),
    5: ("{L}", "5.0", "-5.0"),
    6: ("{L}", "0.0", "5.0"),
    7: ("10.0", "0.0", "0.0"),
}
"""A triangle on each end plane, each holding its feature's witness point, (0, 0, 0) and (L, 0, 0), and a node off
both. ``{L}`` is the beam's length, which the stand-in fills in from the STEP it reads."""

type Blocks = list[tuple[int, int, int, list[list[int]]]]


def msh(blocks: Blocks) -> str:
    """A MSH 4.1 ASCII file of ``NODES`` and ``blocks``, each a dimension, an entity, a gmsh type and rows."""
    lines = ["$MeshFormat", "4.1 0 8", "$EndMeshFormat", "$Nodes", f"1 {len(NODES)} 1 {len(NODES)}"]
    lines += [f"3 1 0 {len(NODES)}", *map(str, NODES), *(" ".join(p) for p in NODES.values())]
    total = sum(len(rows) for *_, rows in blocks)
    lines += ["$EndNodes", "$Elements", f"{len(blocks)} {total} 1 {total}"]
    for dim, entity, kind, rows in blocks:
        lines += [f"{dim} {entity} {kind} {len(rows)}", *(" ".join(map(str, row)) for row in rows)]
    return "\n".join([*lines, "$EndElements", ""])


def at(body: str, length: float = 100.0) -> bytes:
    """The bytes of the mesh ``body`` of a beam ``length`` long, as the stand-in writes it."""
    return body.replace("{L}", repr(length)).encode("ascii")


ENDS = [(2, 1, 2, [[1, 1, 2, 3]]), (2, 2, 2, [[2, 4, 5, 6]])]
SURFACE = msh(ENDS)
VOLUME = msh([*ENDS, (3, 1, 4, [[3, 1, 2, 3, 4], [4, 4, 5, 6, 1]])])
"""Two tetrahedra: element 3 has a face on the x = 0 triangle, and element 4 on the x = L one."""
VOLUME_WITHOUT_LOAD_FACE = msh([(2, 1, 2, [[1, 1, 2, 3]]), (3, 1, 4, [[3, 1, 2, 3, 4]])])
"""The x = L surface holds no triangle, so its faces hold no node."""
VOLUME_OFF_THE_LOAD_FACE = msh([*ENDS, (3, 1, 4, [[3, 1, 2, 3, 7]])])
"""Both end triangles, and one tetrahedron on the held one, with its fourth corner, node 7, off both planes: the
loaded triangle is the face of no volume element, so no node that a solve reads carries its force."""


def gmsh_stand_in(path: Path, *, surface: str = SURFACE, volume: str = VOLUME, **settings: Any) -> Path:
    """The stand-in gmsh in ``path``, writing ``surface`` and ``volume``. Returns the log of its runs."""
    log = path / "gmsh-runs.jsonl"
    given = {"log": str(log), "meshes": {"surface": surface, "volume": volume}, **settings}
    stand_in(
        path,
        "gmsh",
        f"""
        import sys
        sys.path.insert(0, {str(TESTS)!r})
        import gmsh_stand_in
        sys.exit(gmsh_stand_in.main({given!r}))
        """,
    )
    return log


def runs(log: Path) -> list[list[str]]:
    """The arguments of each run of the stand-in that wasn't a version read."""
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def call(kit: Kit, fields: dict[str, Any], *, prepare: Any = None) -> tuple[dict[str, Any], Path]:
    """The reply to one ``solver/mesh`` call with ``mesh_input`` and ``fields``, and its ``outDir``. ``prepare``,
    when given, is called with the ``outDir`` before the call and gives more fields."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/mesh")
        out_dir = Path(params["outDir"])
        more = prepare(out_dir) if prepare else {}
        params["input"] = mesh_input(params["outDir"], **{**fields, **more})
        return kit.checked_call(session, "solver/mesh", params).message, out_dir


def call_mesh(kit: Kit, **fields: Any) -> tuple[dict[str, Any], Path]:
    """The result of one ``solver/mesh`` call with ``mesh_input`` and ``fields``, and its ``outDir``."""
    message, out_dir = call(kit, fields)
    return message["result"], out_dir


def kit_with(tmp_path: Path, folders: tuple[Path, Path, Path]) -> Kit:
    path, root, _ = folders
    return provider_kit(tmp_path, path, root)


def test_the_mesh_and_its_group_map_are_returned_and_the_map_records_the_digest_of_the_mesh_bytes(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_stand_in(folders[0])
    result, out_dir = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"]["status"] == "unknown"
    by_role = {artifact["role"]: artifact for artifact in result["artifacts"]}
    body = (out_dir / "beam.msh").read_bytes()
    assert body == at(VOLUME)
    assert by_role["mesh"]["sha256"] == hashlib.sha256(body).hexdigest()
    group_map = json.loads((out_dir / "beam.groups.json").read_text(encoding="utf-8"))
    assert group_map == {
        "meshSha256": hashlib.sha256(at(VOLUME)).hexdigest(),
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
    gmsh_stand_in(folders[0])
    groups = [*GROUPS, {"id": 3, "role": "keep", "feature": "boss"}]
    result, out_dir = call_mesh(kit_with(tmp_path, folders), groups=groups)
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.feature_unknown: the part's features.json has no feature boss",
    }
    assert result["artifacts"] == []
    assert result.get("output") is None
    assert not (out_dir / "beam.msh").exists()


def test_a_feature_whose_witness_lies_on_no_face_of_the_step_is_fea_feature_unknown(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    log = gmsh_stand_in(folders[0])
    document = json.loads(FEATURES.read_text(encoding="utf-8"))
    [part] = document["parts"].values()
    part["features"]["load_end"]["locator"]["patches"][0]["point_mm"] = [50.0, 0.0, 0.0]
    moved = tmp_path / "features.json"
    moved.write_text(json.dumps(document), encoding="utf-8")
    result, _ = call_mesh(kit_with(tmp_path, folders), features=moved)
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.feature_unknown: feature load_end of the part's features.json resolves to no face of the STEP: "
        "its witness point [50.0, 0.0, 0.0] lies on no face within 1e-06 mm",
    }
    assert result["artifacts"] == []
    assert [run[1] for run in runs(log)] == ["-parse_and_exit"]


def test_a_mesh_gmsh_refuses_is_fea_mesh_failed_with_its_error(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_stand_in(folders[0], refuse=True)
    result, _ = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.mesh_failed: gmsh refused to mesh the STEP: Error   : Could not read file 'part.step'",
    }
    assert result["artifacts"] == []


def test_a_force_on_a_feature_whose_faces_hold_no_mesh_node_is_fea_load_unapplied(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    gmsh_stand_in(folders[0], volume=VOLUME_WITHOUT_LOAD_FACE)
    result, out_dir = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.load_unapplied: the faces of feature load_end, which group 2 loads, hold no node of a volume "
        "element of the mesh",
    }
    assert result["artifacts"] == []
    assert not (out_dir / "beam.msh").exists()


def test_a_loaded_triangle_that_is_the_face_of_no_volume_element_is_fea_load_unapplied(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    """The review's case (PR #1185, round 1): the loaded triangle's three nodes are in the file, but no tetrahedron
    holds them, so the force would reach no node of the volume the solve reads."""
    gmsh_stand_in(folders[0], volume=VOLUME_OFF_THE_LOAD_FACE)
    result, out_dir = call_mesh(kit_with(tmp_path, folders))
    assert result["coverage"] == {
        "status": "fail",
        "reason": "fea.load_unapplied: the faces of feature load_end, which group 2 loads, hold no node of a volume "
        "element of the mesh",
    }
    assert result["artifacts"] == []
    assert result.get("output") is None
    assert sorted(path.name for path in out_dir.iterdir()) == []


def test_both_gmsh_runs_read_one_staged_copy_of_the_step_when_the_caller_saves_it_between_them(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    """The review's case (PR #1185, round 1): the caller's 100 mm beam is replaced, atomically, by a 101 mm one as
    the first gmsh run ends, and the stand-in's volume follows the STEP it reads. The loaded group stays at x = 100,
    the beam the face query saw."""
    step = tmp_path / "part.step"
    step.write_bytes(STEP.read_bytes() + b"/* beam length 100 */\n")
    longer = tmp_path / "longer.step"
    longer.write_bytes(STEP.read_bytes() + b"/* beam length 101 */\n")
    log = gmsh_stand_in(folders[0], replace=[str(longer), str(step)])
    result, out_dir = call_mesh(kit_with(tmp_path, folders), step=str(step))
    assert b"beam length 101" in step.read_bytes()
    assert result["coverage"]["status"] == "unknown"
    assert (out_dir / "beam.msh").read_bytes() == at(VOLUME, 100.0)
    group_map = json.loads((out_dir / "beam.groups.json").read_text(encoding="utf-8"))
    assert group_map["meshSha256"] == hashlib.sha256(at(VOLUME, 100.0)).hexdigest()
    assert [group["nodes"] for group in group_map["groups"]] == [[1, 2, 3], [4, 5, 6]]
    assert len(runs(log)) == 2


def _overwrites_the_step(out_dir: Path) -> dict[str, Any]:
    step = out_dir / "BEAM-0001.step"
    step.write_bytes(STEP.read_bytes())
    return {"step": str(step), "mesh": str(step)}


def _through_a_link(out_dir: Path) -> dict[str, Any]:
    (out_dir / "real").mkdir()
    (out_dir / "real" / "result").write_bytes(b"kept")
    os.symlink("real", out_dir / "alias")
    return {"mesh": f"{out_dir}/real/result", "groupMap": f"{out_dir}/alias/result"}


@pytest.mark.parametrize(
    ("prepare", "kept", "message"),
    [
        (
            _overwrites_the_step,
            "BEAM-0001.step",
            "the input's mesh names its step file, which the provider reads",
        ),
        (
            _through_a_link,
            "real/result",
            "the input's mesh and groupMap name one file, or one inside the other",
        ),
    ],
    ids=["mesh-is-the-step", "mesh-and-map-through-a-link"],
)
def test_an_output_that_resolves_to_an_input_or_the_other_output_is_invalid_params_before_gmsh_starts(
    tmp_path: Path, folders: tuple[Path, Path, Path], prepare: Any, kept: str, message: str
) -> None:
    """The review's cases (PR #1185, round 1): the contract's own example puts the STEP under ``outDir``, so a
    ``mesh`` equal to ``step`` would replace the source, and two output names through two aliases of one folder would
    have the group map replace the mesh just described."""
    log = gmsh_stand_in(folders[0])
    before: dict[str, bytes] = {}

    def prepared(out_dir: Path) -> dict[str, Any]:
        fields = prepare(out_dir)
        before["bytes"] = (out_dir / kept).read_bytes()
        return fields

    reply, out_dir = call(kit_with(tmp_path, folders), {}, prepare=prepared)
    assert reply["error"]["data"]["code"] == "invalid-params"
    assert reply["error"]["message"] == message
    assert (out_dir / kept).read_bytes() == before["bytes"]
    assert runs(log) == []


def test_a_step_without_the_iso_10303_21_header_is_invalid_params_before_gmsh_starts(
    tmp_path: Path, folders: tuple[Path, Path, Path]
) -> None:
    log = gmsh_stand_in(folders[0])
    other = tmp_path / "part.step"
    other.write_bytes(b"solid beam\nendsolid beam\n")
    message, _ = call(kit_with(tmp_path, folders), {"step": str(other)})
    assert message["error"]["data"]["code"] == "invalid-params"
    assert message["error"]["message"] == (
        "the STEP is not an ISO 10303-21 file: it doesn't begin with ISO-10303-21;"
    )
    assert runs(log) == []
