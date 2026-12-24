# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's reader of a topology run's mesh (design-v8.7 §6 Topology optimisation; C-25; M3.21): the id and volume of
each linear tetrahedron of a gmsh MSH 4.1 ASCII file, with the other elements skipped, and a refusal for each way the
bytes aren't that form. A mesh gmsh wrote is read in ``providers/topopt-scikit/host_tests/test_topopt_run.py``."""

from __future__ import annotations

import pytest
from benchhand_core.topopt.msh import MAX_ELEMENTS, MshError, read_cells
from topopt_support import MESH


def test_the_fixed_mesh_reads_as_its_four_tetrahedra_with_their_volumes_and_skips_its_triangle() -> None:
    cells = read_cells(MESH)

    assert {tag: round(volume * 6, 9) for tag, volume in cells.volume.items()} == {1: 1, 2: 1, 3: 4, 4: 1.5}
    assert cells.nodes == {1, 2, 3, 4, 5}


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        (b"4.1 0 8", b"2.2 0 8", "not a gmsh MSH 4.1 ASCII file"),
        (b"3 1 4 4\n", b"3 1 11 4\n", "gmsh type 11, not linear tetrahedra"),
        (b"4 1 2 4 5\n", b"4 1 2 4 6\n", "element 4 names a node the mesh doesn't hold"),
        (b"4 1 2 4 5\n", b"3 1 2 4 5\n", "lists element 3 twice"),
        (b"4 1 2 4 5\n", b"0 1 2 4 5\n", "isn't 1 or more"),
        (b"-3.5 1.5 4\n", b"-3.5 nan 4\n", "three finite coordinates"),
        (b"2 5 1 5\n", b"2 6 1 5\n", "doesn't hold the elements its header counts"),
        (b"3 1 4 4\n", f"3 1 4 {MAX_ELEMENTS + 1}\n".encode(), "holds more elements than it counts"),
        (b"$Nodes\n1 5 1 5\n", b"$Nodes\n1 100001 1 5\n", "over 100000 nodes"),
    ],
)
def test_a_mesh_that_isnt_one_of_linear_tetrahedra_the_core_reads_is_refused(
    old: bytes, new: bytes, why: str
) -> None:
    assert MESH.count(old) == 1
    with pytest.raises(MshError, match=why):
        read_cells(MESH.replace(old, new))


def test_a_mesh_whose_tetrahedra_have_no_volume_is_refused() -> None:
    flat = MESH.replace(b"0 0 1\n", b"0.5 0.5 0\n").replace(b"-3.5 1.5 4\n", b"2 2 0\n")

    with pytest.raises(MshError, match="no volume"):
        read_cells(flat)


def test_a_count_over_the_cap_is_refused_before_any_row_is_read() -> None:
    header = "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n3\n4\n5\n" + "0 0 0\n" * 5
    body = f"{header}$EndNodes\n$Elements\n1 {MAX_ELEMENTS + 1} 1 1\n3 1 4 {MAX_ELEMENTS + 1}\n$EndElements\n"

    with pytest.raises(MshError, match=f"over {MAX_ELEMENTS} volume elements"):
        read_cells(body.encode())
