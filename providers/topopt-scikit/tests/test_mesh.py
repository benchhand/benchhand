# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The MSH 4.1 reader: the ids it keeps and the meshes it refuses. In process: a cap the provider holds can't be
reached through a request without a file of its size."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_topopt_scikit import mesh as reader
from conftest import MESH

TETRAHEDRON = (
    "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
    "$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
    "$Elements\n1 1 7 7\n3 1 4 1\n7 1 2 3 4\n$EndElements\n"
)


def test_the_element_ids_are_the_files_tags_after_its_triangles_not_indices() -> None:
    mesh, _ = reader.read_mesh(str(MESH))

    assert (len(mesh.node_ids), len(mesh.element_ids)) == (675, 2304)
    assert mesh.element_ids[:2].tolist() == [57, 58]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (TETRAHEDRON.replace("7 1 2 3 4", "7 1 2 3 9"), "a volume element of the mesh names a node the mesh doesn't hold"),
        (TETRAHEDRON.replace("1 4 1 4\n", "1 5 1 4\n"), "the mesh's $Nodes section doesn't hold the nodes its header counts"),
        (TETRAHEDRON.replace("4.1 0 8", "2.2 0 8"), "the mesh is not a gmsh MSH 4.1 ASCII file"),
        (TETRAHEDRON.replace("$EndElements\n", ""), "the mesh's $Elements section has no end"),
        (TETRAHEDRON.replace("0 0 1\n$EndNodes", "0 0 nan\n$EndNodes"), "the mesh has a node coordinate that isn't a finite number"),
    ],
)  # fmt: skip
def test_a_malformed_mesh_is_refused_with_its_reason(body: str, expected: str) -> None:
    with pytest.raises(reader.MeshError) as refused:
        reader.parse_mesh(body.encode())

    assert str(refused.value) == expected


def test_a_mesh_over_the_element_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "MAX_ELEMENTS", 2303)

    with pytest.raises(reader.MeshError) as refused:
        reader.read_mesh(str(MESH))

    assert str(refused.value) == "the mesh has over 2303 volume elements"


def test_a_mesh_over_the_byte_cap_is_refused_before_it_is_parsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "MAX_MESH_BYTES", len(TETRAHEDRON) - 1)
    path = tmp_path / "mesh.msh"
    path.write_text(TETRAHEDRON, encoding="ascii")

    with pytest.raises(reader.MeshError) as refused:
        reader.read_mesh(str(path))

    assert str(refused.value) == f"the input's mesh is over the limit of {len(TETRAHEDRON) - 1} bytes"
