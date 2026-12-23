# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the provider refuses before any iteration: the two refusal codes of ``SolverDensityOutput``, and the
``invalid-params`` of a request whose mesh or group map doesn't hold what it names (C-25). Every group a request
names is checked before its supports are judged. scikit-topt isn't loaded for any of these, so each call is a
provider start and one reply."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from benchhand_provider.conformance.cases import Kit
from conftest import (
    GROUP_MAP,
    HELD,
    KEPT,
    LOADED,
    MESH,
    METHOD,
    TIP,
    call,
    cantilever_input,
    error_of,
    group_entry,
    group_map_with,
    result_of,
    write_problem,
)
from fixtures.cantilever import block

OTHER_HELD = 4
"""A second held group, which ``_with_other_held`` adds: the same end face as group 1, by another id."""

REFUSAL_FIGURES = ("iterations", "compliance", "achievedVolumeFraction", "elements")


def _files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


def test_a_design_space_with_no_held_face_is_topopt_no_support_with_no_figures_and_no_field(kit: Kit) -> None:
    message, out_dir = call(kit, cantilever_input(cases=[{**TIP, "held": []}]))

    result = result_of(message)
    assert result["output"] == {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
    assert result["coverage"] == {
        "status": "fail",
        "reason": "topopt.no_support: load case tip holds no group",
    }
    assert result["artifacts"] == []
    assert _files(out_dir) == []


@pytest.mark.parametrize("keep", [1, 2, 3], ids=["one node", "two nodes", "three on a line"])
def test_held_nodes_on_one_line_are_topopt_no_support(kit: Kit, tmp_path: Path, keep: int) -> None:
    def fewer(value: dict[str, Any]) -> None:
        value["groups"][0]["nodes"] = value["groups"][0]["nodes"][:keep]

    message, out_dir = call(kit, cantilever_input(groupMap=str(group_map_with(tmp_path, fewer))))

    result = result_of(message)
    assert result["output"] == {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
    assert result["coverage"]["reason"] == (
        "topopt.no_support: the held nodes lie on one line, so they don't stop the part turning"
    )
    assert _files(out_dir) == []


def _with_other_held(value: dict[str, Any]) -> None:
    value["groups"].append({**value["groups"][0], "id": OTHER_HELD, "feature": "fixed_end_again"})


def test_cases_that_hold_different_valid_held_groups_are_topopt_cases_unsupported(
    kit: Kit, tmp_path: Path
) -> None:
    other = {"id": "pad", "held": [OTHER_HELD], "loads": [{"group": LOADED, "forceN": [0.0, 0.0, 10.0]}]}
    group_map = group_map_with(tmp_path, _with_other_held)

    message, out_dir = call(kit, cantilever_input(groupMap=str(group_map), cases=[TIP, other]))

    result = result_of(message)
    assert result["output"] == {
        "converged": False,
        "code": "topopt.cases_unsupported",
        "libraryVersion": "0.3.15",
    }
    assert result["coverage"]["status"] == "fail"
    assert not any(figure in result["output"] for figure in REFUSAL_FIGURES)
    assert _files(out_dir) == []


def test_a_second_case_holding_a_kept_group_is_refused_for_its_role_not_for_its_supports(kit: Kit) -> None:
    other = {"id": "pad", "held": [HELD, KEPT], "loads": [{"group": LOADED, "forceN": [0.0, 0.0, 10.0]}]}

    message, out_dir = call(kit, cantilever_input(cases=[TIP, other]))

    assert error_of(message) == (
        "invalid-params",
        "the request uses group 3 as held, but the group map says keep",
    )
    assert _files(out_dir) == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"keep": [9]}, "the request names group 9, which the group map doesn't hold"),
        ({"meshSha256": "0" * 64}, "the mesh's digest isn't the input's meshSha256"),
        (
            {"cases": [{**TIP, "held": [], "loads": [{"group": HELD, "forceN": [0.0, -1.0, 0.0]}]}]},
            "the request uses group 1 as loaded, but the group map says held",
        ),
    ],
    ids=["a kept group the map lacks", "another mesh", "a held group loaded"],
)
def test_a_case_with_no_held_group_is_refused_for_a_group_the_map_doesnt_match_first(
    kit: Kit, changes: dict[str, Any], expected: str
) -> None:
    density_input = cantilever_input(cases=[{**TIP, "held": []}])
    density_input.update(changes)

    message, _ = call(kit, density_input)

    assert error_of(message) == ("invalid-params", expected)


def test_a_part_of_the_mesh_that_no_held_group_touches_is_topopt_no_support(kit: Kit, tmp_path: Path) -> None:
    """Two blocks 20 mm apart: the first held at x = 0, the load on the far end of the second, which is free."""
    first, first_cells = block((20.0, 10.0, 10.0))
    second, second_cells = block((20.0, 10.0, 10.0), (40.0, 0.0, 0.0))
    points = np.concatenate([first, second])
    cells = first_cells + [[node + len(first) for node in cell] for cell in second_cells]
    held = np.flatnonzero(points[:, 0] == 0.0)
    loaded = np.flatnonzero(points[:, 0] == 60.0)
    files = write_problem(
        tmp_path,
        points,
        cells,
        [group_entry(HELD, "held", held, cells), group_entry(LOADED, "loaded", loaded, cells)],
    )

    message, out_dir = call(kit, cantilever_input(**files))

    result = result_of(message)
    assert result["output"] == {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
    assert result["coverage"] == {
        "status": "fail",
        "reason": f"topopt.no_support: the mesh has 2 parts that share no face, and the part with node "
        f"{len(first) + 1} touches no held group, so nothing stops it moving",
    }
    assert _files(out_dir) == []


def _joined(origin: tuple[float, float, float]) -> tuple[np.ndarray, list[list[int]]]:
    """Two 20 x 10 x 10 mm blocks, the second at ``origin``, with the nodes where they touch merged."""
    first, first_cells = block((20.0, 10.0, 10.0))
    second, second_cells = block((20.0, 10.0, 10.0), origin)
    points, index = np.unique(np.concatenate([first, second]), axis=0, return_inverse=True)
    index = index.ravel()
    cells = [[int(index[node]) for node in cell] for cell in first_cells]
    cells += [[int(index[node + len(first)]) for node in cell] for cell in second_cells]
    return points, cells


@pytest.mark.parametrize(
    ("origin", "shared"),
    [((20.0, 10.0, 10.0), 1), ((20.0, 10.0, 0.0), 3)],
    ids=["at a node", "along an edge"],
)
def test_a_block_hinged_to_the_held_one_at_a_node_or_an_edge_is_a_second_part_and_topopt_no_support(
    kit: Kit, tmp_path: Path, origin: tuple[float, float, float], shared: int
) -> None:
    """The first block held at x = 0 and the second loaded at its far end, x = 40. They share no face, so the
    second can turn about the node or the edge they share, whatever holds the first."""
    points, cells = _joined(origin)
    assert len(points) == 2 * len(block((20.0, 10.0, 10.0))[0]) - shared
    held = np.flatnonzero(points[:, 0] == 0.0)
    loaded = np.flatnonzero(points[:, 0] == 40.0)
    files = write_problem(
        tmp_path,
        points,
        cells,
        [group_entry(HELD, "held", held, cells), group_entry(LOADED, "loaded", loaded, cells)],
    )

    message, out_dir = call(kit, cantilever_input(**files, maxIterations=3))

    result = result_of(message)
    assert result["output"] == {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
    reason = result["coverage"]["reason"]
    assert reason.startswith(
        "topopt.no_support: the mesh has 2 parts that share no face, and the part with node "
    )
    first_of_part = min(min(cell) for cell in cells if min(points[cell][:, 0]) >= 20.0)
    assert f"the part with node {first_of_part + 1} " in reason
    assert _files(out_dir) == []


def _add_element(value: dict[str, Any]) -> None:
    value["groups"][1]["elements"].append(99999)


def _add_node(value: dict[str, Any]) -> None:
    value["groups"][0]["nodes"].append(99999)


def _other_digest(value: dict[str, Any]) -> None:
    value["meshSha256"] = "0" * 64


def _element_zero(value: dict[str, Any]) -> None:
    value["groups"][0]["elements"][0] = 0


def _two_of_one_group(value: dict[str, Any]) -> None:
    value["groups"].append(value["groups"][0])


MAP_REFUSALS = {
    "an element the mesh lacks": (_add_element, "the group map's group 2 names element 99999, which the mesh doesn't hold"),
    "a node the mesh lacks": (_add_node, "the group map's group 1 names node 99999, which the mesh doesn't hold"),
    "another mesh's digest": (_other_digest, "the group map's meshSha256 isn't the digest of the mesh"),
    "an element id of 0": (_element_zero, "the group map breaks SolverGroupMap at /groups/0/elements/0: 0 is less than the minimum of 1"),
    "one group twice": (_two_of_one_group, "the group map holds group 1 twice"),
}  # fmt: skip


def _raw_map(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "groups.json"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_group_map_that_names_one_key_twice_is_refused_not_read_as_its_last(
    kit: Kit, tmp_path: Path
) -> None:
    text = GROUP_MAP.read_text(encoding="utf-8").replace(
        '"role": "held",', '"role": "keep", "role": "held",', 1
    )

    message, _ = call(kit, cantilever_input(groupMap=str(_raw_map(tmp_path, text))))

    assert error_of(message) == ("invalid-params", "the group map names the key 'role' twice in one object")


def test_a_group_map_nested_past_the_decoders_depth_is_refused_as_not_json(kit: Kit, tmp_path: Path) -> None:
    message, _ = call(kit, cantilever_input(groupMap=str(_raw_map(tmp_path, "[" * 100_000 + "]" * 100_000))))

    assert error_of(message) == ("invalid-params", "the input's group map is not JSON")


@pytest.mark.parametrize("label", MAP_REFUSALS)
def test_a_group_map_that_doesnt_match_its_mesh_is_refused_with_invalid_params(
    kit: Kit, tmp_path: Path, label: str
) -> None:
    change, expected = MAP_REFUSALS[label]

    message, out_dir = call(kit, cantilever_input(groupMap=str(group_map_with(tmp_path, change))))

    assert error_of(message) == ("invalid-params", expected)
    assert _files(out_dir) == []


REQUEST_REFUSALS = {
    "a group the map doesn't hold": (
        {"keep": [9]},
        "the request names group 9, which the group map doesn't hold",
    ),
    "a kept group held": (
        {"cases": [{**TIP, "held": [KEPT]}]},
        "the request uses group 3 as held, but the group map says keep",
    ),
    "a held group loaded": (
        {"cases": [{**TIP, "loads": [{"group": HELD, "forceN": [0.0, -1.0, 0.0]}]}]},
        "the request uses group 1 as loaded, but the group map says held",
    ),
    "another digest": (
        {"meshSha256": "0" * 64},
        "the mesh's digest isn't the input's meshSha256",
    ),
}


@pytest.mark.parametrize("label", REQUEST_REFUSALS)
def test_a_request_naming_what_the_mesh_and_map_dont_hold_is_refused_with_invalid_params(
    kit: Kit, label: str
) -> None:
    changes, expected = REQUEST_REFUSALS[label]

    message, _ = call(kit, cantilever_input(**changes))

    assert error_of(message) == ("invalid-params", expected)


def test_a_loaded_group_that_shares_a_node_with_a_held_one_is_refused(kit: Kit, tmp_path: Path) -> None:
    def share(value: dict[str, Any]) -> None:
        value["groups"][1]["nodes"].append(value["groups"][0]["nodes"][0])

    message, _ = call(kit, cantilever_input(groupMap=str(group_map_with(tmp_path, share))))

    assert error_of(message) == (
        "invalid-params",
        "the loaded group 2 shares a node with a held group, which would take part of its force",
    )


def test_a_field_outside_out_dir_is_refused_before_anything_is_read(kit: Kit, tmp_path: Path) -> None:
    message, _ = call(kit, cantilever_input(field=str(tmp_path / "density.vtu")))

    assert error_of(message) == (
        "invalid-params",
        "the input's field is not a plain path beneath the request's outDir",
    )
    assert not (tmp_path / "density.vtu").exists()


def test_a_field_whose_parent_is_a_link_is_refused_before_the_run(kit: Kit, tmp_path: Path) -> None:
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        out_dir = Path(params["outDir"])
        (out_dir / "real").mkdir()
        (out_dir / "topopt").symlink_to(out_dir / "real", target_is_directory=True)
        params["input"] = cantilever_input(field=f"{out_dir}/topopt/density.vtu")
        message = kit.checked_call(session, METHOD, params).message

    assert error_of(message) == (
        "invalid-params",
        "the input's field passes through a symbolic link beneath the request's outDir",
    )
    assert _files(out_dir) == []


@pytest.mark.parametrize(("source", "original"), [("mesh", MESH), ("groupMap", GROUP_MAP)])
def test_a_field_at_the_path_of_an_input_is_refused_and_the_input_is_kept(
    kit: Kit, source: str, original: Path
) -> None:
    """The core's copy of the mesh or the group map lies where the field would go: publishing the field would
    rename the VTU onto it."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, METHOD)
        field = Path(params["outDir"]) / "topopt" / "density.vtu"
        field.parent.mkdir()
        field.write_bytes(original.read_bytes())
        params["input"] = cantilever_input(maxIterations=3, field=str(field), **{source: str(field)})
        message = kit.checked_call(session, METHOD, params).message

    assert error_of(message) == (
        "invalid-params",
        f"the input's field is the input's {source} or lies inside it, so writing the field would replace a file "
        "the run reads",
    )
    assert field.read_bytes() == original.read_bytes()


def test_an_input_that_breaks_the_definition_names_the_schema_path(kit: Kit) -> None:
    message, _ = call(kit, cantilever_input(volumeFraction=0))

    assert message["error"]["data"]["code"] == "invalid-params"
    assert message["error"]["data"]["detail"] == {
        "pointer": "/input/volumeFraction",
        "schemaPath": "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/SolverDensityInput/properties/volumeFraction/exclusiveMinimum",
    }  # fmt: skip


def test_a_mesh_that_is_a_symbolic_link_is_refused_not_followed(kit: Kit, tmp_path: Path) -> None:
    link = tmp_path / "mesh.msh"
    link.symlink_to(MESH)

    message, _ = call(kit, cantilever_input(mesh=str(link)))

    code, text = error_of(message)
    assert code == "invalid-params"
    assert text.startswith("the input's mesh can't be opened")


def test_a_mesh_of_second_order_tetrahedra_is_refused(kit: Kit, tmp_path: Path) -> None:
    body = (
        "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n$Nodes\n1 10 1 10\n3 1 0 10\n"
        + "".join(f"{n}\n" for n in range(1, 11))
        + "".join(f"{n} 0 0\n" for n in range(10))
        + "$EndNodes\n$Elements\n1 1 1 1\n3 1 11 1\n1 1 2 3 4 5 6 7 8 9 10\n$EndElements\n"
    ).encode()
    mesh = tmp_path / "quadratic.msh"
    mesh.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()

    message, _ = call(kit, cantilever_input(mesh=str(mesh), meshSha256=digest))

    assert error_of(message) == (
        "invalid-params",
        "the mesh has volume elements of gmsh type 11; the run takes linear tetrahedra",
    )
