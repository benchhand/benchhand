# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the provider refuses before any iteration: the two refusal codes of ``SolverDensityOutput``, and the
``invalid-params`` of a request whose mesh or group map doesn't hold what it names (C-25). scikit-topt isn't loaded
for any of these, so each call is a provider start and one reply."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from conftest import (
    HELD,
    KEPT,
    LOADED,
    MESH,
    METHOD,
    TIP,
    call,
    cantilever_input,
    error_of,
    group_map_with,
    result_of,
)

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


def test_cases_that_hold_different_groups_are_topopt_cases_unsupported(kit: Kit) -> None:
    other = {"id": "pad", "held": [HELD, KEPT], "loads": [{"group": LOADED, "forceN": [0.0, 0.0, 10.0]}]}

    message, out_dir = call(kit, cantilever_input(cases=[TIP, other]))

    result = result_of(message)
    assert result["output"] == {
        "converged": False,
        "code": "topopt.cases_unsupported",
        "libraryVersion": "0.3.15",
    }
    assert result["coverage"]["status"] == "fail"
    assert not any(figure in result["output"] for figure in REFUSAL_FIGURES)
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
