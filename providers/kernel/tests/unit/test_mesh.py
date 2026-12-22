# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The mesh checks of the export (spec 016, FR-033; bead bhn-ghdsf): a mesh that is open, wound inward or cracked
fails by the condition it breaks, and the 3MF and the STL of a part hold the same triangles.

Ported from the prototype's ``test_threemf.py`` (``MeasureTests`` and ``test_the_3mf_holds_the_triangles_the_stl_holds``)
and ``test_cad_model.py::test_a_cracked_stl_fails_check``, as behaviour. The checks take triangles, so no kernel is
installed or needed."""

from __future__ import annotations

import struct
from collections.abc import Sequence

import pytest
from benchhand_kernel import mesh, threemf

CUBE_VERTICES = [
    (0.0, 0.0, 0.0),
    (10.0, 0.0, 0.0),
    (10.0, 10.0, 0.0),
    (0.0, 10.0, 0.0),
    (0.0, 0.0, 10.0),
    (10.0, 0.0, 10.0),
    (10.0, 10.0, 10.0),
    (0.0, 10.0, 10.0),
]
CUBE_TRIANGLES = [
    (0, 2, 1),
    (0, 3, 2),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (1, 2, 6),
    (1, 6, 5),
    (2, 3, 7),
    (2, 7, 6),
    (3, 0, 4),
    (3, 4, 7),
]
CRACK = "3 edges aren't shared by two triangles, the first from (0.000000, 10.000000, 0.000000) to (0.000000, 0.000000, 10.000000)"


def stl(vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]]) -> bytes:
    """A binary STL as an exporter writes one: an 80-byte header, the count, then 50 bytes a triangle."""
    body = b"".join(
        struct.pack("<12fH", 0.0, 0.0, 0.0, *vertices[a], *vertices[b], *vertices[c], 0)
        for a, b, c in triangles
    )
    return b"benchhand".ljust(80, b" ") + struct.pack("<I", len(triangles)) + body


def test_the_cube_is_closed_wound_outward_and_measured() -> None:
    report = mesh.measure(CUBE_VERTICES, CUBE_TRIANGLES)

    assert (report.closed, report.winding_consistent, report.outward, report.crack) == (
        True,
        True,
        True,
        None,
    )
    assert (report.triangles, report.shells) == (12, 1)
    assert report.volume_mm3 == pytest.approx(1000.0)
    assert report.area_mm2 == pytest.approx(600.0)
    assert report.bbox_mm == ((0.0, 0.0, 0.0), (10.0, 10.0, 10.0))
    assert mesh.broken_conditions(report) == ()


def test_a_missing_triangle_is_a_crack() -> None:
    report = mesh.measure(CUBE_VERTICES, CUBE_TRIANGLES[:-1])

    assert (report.closed, report.crack) == (False, CRACK)
    assert mesh.broken_conditions(report) == ("closed",)


def test_one_reversed_triangle_breaks_the_winding() -> None:
    flipped = [*CUBE_TRIANGLES[:-1], CUBE_TRIANGLES[-1][::-1]]

    report = mesh.measure(CUBE_VERTICES, flipped)

    assert (report.closed, report.winding_consistent, report.outward) == (True, False, False)
    assert mesh.broken_conditions(report) == ("winding_consistent",)


def test_a_mesh_wound_inward_has_negative_volume_and_breaks_only_outward() -> None:
    report = mesh.measure(CUBE_VERTICES, [triangle[::-1] for triangle in CUBE_TRIANGLES])

    assert (report.closed, report.winding_consistent, report.outward) == (True, True, False)
    assert report.volume_mm3 == pytest.approx(-1000.0)
    assert mesh.broken_conditions(report) == ("outward",)


def _two_cubes(inward: bool) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """The 10 mm cube and, apart from it at x = 20 mm, a 1 mm cube, wound inward when ``inward``."""
    small = [(20.0 + x / 10.0, y / 10.0, z / 10.0) for x, y, z in CUBE_VERTICES]
    second = [(a + 8, b + 8, c + 8) for a, b, c in CUBE_TRIANGLES]
    if inward:
        second = [triangle[::-1] for triangle in second]
    return [*CUBE_VERTICES, *small], [*CUBE_TRIANGLES, *second]


def test_an_inward_shell_beside_a_larger_outward_one_breaks_outward() -> None:
    """Both cubes are closed and consistently wound, and the whole mesh's volume, 1000 - 1 mm^3, is positive: only
    the volume of each shell shows the small one is turned inside out."""
    report = mesh.measure(*_two_cubes(inward=True))

    assert (report.shells, report.closed, report.winding_consistent, report.outward) == (2, True, True, False)
    assert report.volume_mm3 == pytest.approx(999.0)
    assert mesh.broken_conditions(report) == ("outward",)


def test_two_shells_both_wound_outward_pass() -> None:
    report = mesh.measure(*_two_cubes(inward=False))

    assert (report.shells, report.outward, report.volume_mm3) == (2, True, pytest.approx(1001.0))
    assert mesh.broken_conditions(report) == ()


def _box_with_cavity(
    *, outer_inward: bool = False, cavity_inward: bool = True
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """The 10 mm cube with a sealed 2 mm cube of void at its middle. The cavity's walls are wound into the void
    (negative volume) when ``cavity_inward``, as a correctly wound solid has them; ``outer_inward`` turns the outer
    skin over."""
    inner = [(4.0 + x / 5.0, 4.0 + y / 5.0, 4.0 + z / 5.0) for x, y, z in CUBE_VERTICES]
    outer_triangles = [(c, b, a) for a, b, c in CUBE_TRIANGLES] if outer_inward else CUBE_TRIANGLES
    cavity = [(a + 8, b + 8, c + 8) for a, b, c in CUBE_TRIANGLES]
    if cavity_inward:
        cavity = [(c, b, a) for a, b, c in cavity]
    return [*CUBE_VERTICES, *inner], [*outer_triangles, *cavity]


def test_a_solid_with_a_sealed_cavity_wound_into_the_void_is_wound_outward() -> None:
    """The cavity's shell has a negative signed volume, as it must: its normals point out of the material."""
    report = mesh.measure(*_box_with_cavity())

    assert (report.shells, report.closed, report.winding_consistent, report.outward) == (2, True, True, True)
    assert report.volume_mm3 == pytest.approx(1000.0 - 8.0)
    assert mesh.broken_conditions(report) == ()


@pytest.mark.parametrize(
    ("outer_inward", "cavity_inward"),
    [(True, True), (False, False), (True, False)],
    ids=["outer-skin-reversed", "cavity-wound-as-a-solid", "both-reversed"],
)
def test_a_shell_wound_against_its_nesting_breaks_outward(outer_inward: bool, cavity_inward: bool) -> None:
    report = mesh.measure(*_box_with_cavity(outer_inward=outer_inward, cavity_inward=cavity_inward))

    assert (report.closed, report.winding_consistent, report.outward) == (True, True, False)
    assert mesh.broken_conditions(report) == ("outward",)


@pytest.mark.parametrize("z", [4.0, 5.0], ids=["rounded-below-0", "rounded-above-0"])
def test_a_closed_inner_shell_of_no_volume_breaks_outward(z: float) -> None:
    """A tetrahedron folded flat inside the box: its edges pair and its winding is consistent, but at its odd depth
    it encloses no void. Its signed volume is 0, which the sum rounds to about 1e-16 of either sign, not negative."""
    flat = [(4.0, 4.0, z), (6.0, 4.0, z), (4.0, 6.0, z), (4.5, 4.5, z)]
    folded = [(8, 10, 9), (8, 9, 11), (9, 10, 11), (8, 11, 10)]

    report = mesh.measure([*CUBE_VERTICES, *flat], [*CUBE_TRIANGLES, *folded])

    assert (report.shells, report.closed, report.winding_consistent) == (2, True, True)
    assert report.volume_mm3 == pytest.approx(1000.0)
    assert report.outward is False
    assert mesh.broken_conditions(report) == ("outward",)


def test_a_vertex_duplicated_in_place_leaves_the_mesh_open() -> None:
    vertices = [*CUBE_VERTICES, CUBE_VERTICES[0]]
    triangles = [(8, 2, 1), *CUBE_TRIANGLES[1:]]  # the first triangle uses a copy of vertex 0

    report = mesh.measure(vertices, triangles)

    assert report.closed is False
    assert mesh.broken_conditions(report) == ("closed",)


def test_an_open_cube_names_its_first_open_edge_and_a_triangle_with_a_repeated_vertex_is_left_out() -> None:
    open_cube = CUBE_TRIANGLES[2:]  # the bottom is missing
    with_collapsed = [*CUBE_TRIANGLES, (0, 0, 1)]

    open_report = mesh.measure(CUBE_VERTICES, open_cube)
    collapsed_report = mesh.measure(CUBE_VERTICES, with_collapsed)

    assert open_report.crack == (
        "4 edges aren't shared by two triangles, the first from (0.000000, 0.000000, 0.000000) to (10.000000, 0.000000, 0.000000)"
    )
    assert (collapsed_report.triangles, collapsed_report.closed, collapsed_report.outward) == (12, True, True)


def test_a_mesh_with_an_index_past_its_vertices_or_no_triangle_is_refused() -> None:
    with pytest.raises(mesh.MeshError, match="a triangle names a vertex past the ones given"):
        mesh.measure(CUBE_VERTICES, [(0, 1, 8)])
    with pytest.raises(mesh.MeshError, match="the mesh has no triangle with three different vertices"):
        mesh.measure(CUBE_VERTICES, [(0, 0, 1)])


def test_a_cracked_stl_fails_check() -> None:
    data = stl(CUBE_VERTICES, CUBE_TRIANGLES)
    cracked = data[:80] + struct.pack("<I", struct.unpack_from("<I", data, 80)[0] - 1) + data[84:-50]

    good = mesh.measure(*mesh.read_stl(data))
    report = mesh.measure(*mesh.read_stl(cracked))

    assert mesh.broken_conditions(good) == ()
    assert (report.closed, report.triangles, report.crack) == (False, 11, CRACK)
    assert mesh.broken_conditions(report) == ("closed",)


def test_a_binary_stl_reads_back_as_indexed_triangles_with_shared_corners_merged() -> None:
    vertices, triangles = mesh.read_stl(stl(CUBE_VERTICES, CUBE_TRIANGLES))

    assert len(vertices) == 8
    assert len(triangles) == 12
    assert mesh.measure(vertices, triangles).volume_mm3 == pytest.approx(1000.0)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"solid cube\nendsolid cube\n", "the file is too short to be a binary STL"),
        (
            stl(CUBE_VERTICES, CUBE_TRIANGLES)[:-1],
            "the file holds 683 bytes, and a binary STL of 12 triangles holds 684",
        ),
        (
            stl(CUBE_VERTICES, CUBE_TRIANGLES) + b"\0",
            "the file holds 685 bytes, and a binary STL of 12 triangles holds 684",
        ),
    ],
    ids=["ascii", "short", "long"],
)
def test_a_file_that_is_not_a_binary_stl_of_its_own_size_is_refused(data: bytes, message: str) -> None:
    with pytest.raises(mesh.MeshError, match=message):
        mesh.read_stl(data)


def _thirds() -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """The cube again, with corners at 0 and 10/3 mm: no coordinate is exact in six decimals or in 32 bits."""
    return [(x / 3.0, y / 3.0, z / 3.0) for x, y, z in CUBE_VERTICES], CUBE_TRIANGLES


def test_the_3mf_holds_the_triangles_the_stl_holds() -> None:
    vertices, triangles = _thirds()
    package = threemf.read(threemf.dumps(vertices, triangles, name="TST-0001"))
    (written,) = package.objects
    from_stl = mesh.read_stl(stl(vertices, triangles))

    assert mesh.same_triangles((written.vertices, written.triangles), from_stl) is None
    assert written.vertices[2] == (3.333333, 3.333333, 0.0)
    assert (
        from_stl[0][1] != written.vertices[2]
    )  # the two files don't hold the same numbers, only the same corners
    shuffled = [triangles[index] for index in (5, 3, 11, 0, 8, 1, 10, 4, 7, 2, 9, 6)]
    assert mesh.same_triangles((written.vertices, written.triangles), (vertices, shuffled)) is None


def test_a_3mf_and_an_stl_that_differ_by_a_triangle_a_winding_or_a_corner_do_not_hold_the_same_triangles() -> (
    None
):
    vertices, triangles = _thirds()
    (written,) = threemf.read(threemf.dumps(vertices, triangles, name="TST-0001")).objects
    package = (written.vertices, written.triangles)
    moved = [*vertices[:6], (vertices[6][0] + 0.01, vertices[6][1], vertices[6][2]), vertices[7]]

    assert mesh.same_triangles(package, (vertices, triangles[:-1])) == (
        "the first mesh holds 12 triangles and the second 11"
    )
    flipped = [*triangles[:-1], triangles[-1][::-1]]
    assert mesh.same_triangles(package, (vertices, flipped)) is not None
    difference = mesh.same_triangles(package, (moved, triangles))
    assert difference is not None
    assert difference.startswith("triangle 2 of the first mesh")
    assert mesh.same_triangles(package, (moved, triangles), tolerance_mm=0.1) is None


def test_a_cube_edge_split_closer_to_a_corner_than_six_decimals_hold_is_not_written_as_a_3mf() -> None:
    """The bottom-front edge, from the origin to (10, 0, 0), split in both faces at 0.0000004 mm. The mesh is
    closed and outward, and its STL keeps the new corner, since float32 holds it. Six decimals write it at the
    origin, so two faces would keep distinct indices and lose their area: the writer refuses the mesh rather than
    write one the check did not measure."""
    vertices = [*CUBE_VERTICES, (0.0000004, 0.0, 0.0)]
    split = {(0, 2, 1): [(0, 2, 8), (8, 2, 1)], (0, 1, 5): [(0, 8, 5), (8, 1, 5)]}
    triangles = [each for triangle in CUBE_TRIANGLES for each in split.get(triangle, [triangle])]

    report = mesh.measure(vertices, triangles)
    from_stl = mesh.read_stl(stl(vertices, triangles))

    assert (report.triangles, mesh.broken_conditions(report)) == (14, ())
    assert (len(from_stl[0]), mesh.broken_conditions(mesh.measure(*from_stl))) == (9, ())
    with pytest.raises(
        threemf.ThreeMFError, match=r"the triangle \(0, 2, 8\) has no area once its corners are"
    ):
        threemf.dumps(vertices, triangles, name="TST-0001")
