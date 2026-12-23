# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The MSH 4.1 reader: the ids it keeps, the meshes it refuses and the memory it takes. In process: a cap the
provider holds can't be reached through a request without a file of its size."""

from __future__ import annotations

import os
import tracemalloc
from pathlib import Path

import pytest
from benchhand_topopt_scikit import mesh as reader
from conftest import MESH

TWO_TETRAHEDRA = (
    "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
    "$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n0 0 0\n1 0 0\n0 1 0\n0 0 1\n1 1 1\n$EndNodes\n"
    "$Elements\n1 2 7 8\n3 1 4 2\n7 1 2 3 4\n8 2 3 4 5\n$EndElements\n"
)
"""Two tetrahedra that share a face: rows of four and six numbers in place of their two rows of five hold the
same ten numbers."""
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
        (TWO_TETRAHEDRA.replace("7 1 2 3 4\n8 2 3 4 5", "7 1 2 3\n4 8 2 3 4 5"), "a linear tetrahedron of the mesh isn't one tag and four nodes on its line"),
        (TWO_TETRAHEDRA.replace("8 2 3 4 5", "8 2 3 4 4"), "the mesh's element 8 names one node twice"),
        (TWO_TETRAHEDRA.replace("1 1 1\n$EndNodes", "0.5 0.5 0\n$EndNodes"), "the mesh's element 8 is degenerate: its four nodes don't span a volume"),
        (TETRAHEDRON.replace("$Nodes\n1 4 1 4\n3 1 0 4\n1\n2\n3\n4\n0 0 0\n1 0 0\n0 1 0\n0 0 1\n", "$Nodes\n0 0 0 0\n"), "a volume element of the mesh names a node the mesh doesn't hold"),
        (TETRAHEDRON.replace("3 1 4 1\n", f"3 1 4 {reader.MAX_ELEMENTS + 1}\n").replace("1 1 7 7", f"1 {reader.MAX_ELEMENTS + 1} 7 7"), f"the mesh has over {reader.MAX_ELEMENTS} volume elements"),
        (TETRAHEDRON.replace("1 4 1 4\n", f"1 {reader.MAX_NODES + 1} 1 4\n"), f"the mesh has over {reader.MAX_NODES} nodes"),
        (TETRAHEDRON.replace("3 1 0 4\n1\n", "3 1 0 4\n0\n").replace("7 1 2 3 4", "7 0 2 3 4"), "a node tag of the mesh isn't a positive number"),
        (TETRAHEDRON.replace("3 1 0 4\n1\n", "3 1 0 4\n-1\n").replace("7 1 2 3 4", "7 -1 2 3 4"), "a node tag of the mesh isn't a positive number"),
        (TETRAHEDRON.replace("7 1 2 3 4", "0 1 2 3 4"), "a linear tetrahedron of the mesh has a tag or a node tag that isn't a positive number"),
        (TETRAHEDRON.replace("7 1 2 3 4", "-7 1 2 3 4"), "a linear tetrahedron of the mesh has a tag or a node tag that isn't a positive number"),
        (TETRAHEDRON.replace("7 1 2 3 4", "7 1 2 3 -4"), "a linear tetrahedron of the mesh has a tag or a node tag that isn't a positive number"),
        (TETRAHEDRON.replace("$EndMeshFormat\n", "$EndMeshFormat\n$Comments\n" + "1 " * reader.MAX_LINE_BYTES + "\n$EndComments\n"), f"the mesh has a line over {reader.MAX_LINE_BYTES} bytes"),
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


def test_a_fifo_with_no_writer_is_refused_by_its_type_without_waiting_for_one(tmp_path: Path) -> None:
    fifo = tmp_path / "mesh.msh"
    os.mkfifo(fifo)

    with pytest.raises(reader.MeshError) as refused:
        reader.read_mesh(str(fifo))

    assert str(refused.value) == "the input's mesh is not a regular file"


def test_a_device_is_refused_by_its_type() -> None:
    with pytest.raises(reader.MeshError) as refused:
        reader.read_mesh("/dev/zero")

    assert str(refused.value) == "the input's mesh is not a regular file"


def test_the_reader_copies_no_section_whole_it_reads_one_line_at_a_time() -> None:
    """A mesh of 4 MiB in a section the run skips: the reader's peak beyond the file's own bytes is far under the
    file's size, where a copy as text, as lines or as tokens would be its size or several times it."""
    filler = "$Comments\n" + "1 2 3 4 5 6 7\n" * (4 * 1024**2 // 14) + "$EndComments\n"
    body = TETRAHEDRON.replace("$EndMeshFormat\n", "$EndMeshFormat\n" + filler).encode()

    tracemalloc.start()
    try:
        reader.parse_mesh(body)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < len(body) // 16
