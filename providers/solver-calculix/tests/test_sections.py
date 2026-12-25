# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The nominal stress of the sections through a zone (``sections``; design-v8.7 §6 Strength eligibility, C-06; bead
bhn-1n1pz), on meshes of the test's own: boxes of cubes, each cut into six tetrahedra along its diagonal, which
meet face to face, with the forces a balanced solve gives at the held and loaded faces' nodes."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable

import pytest
from benchhand_solver_calculix.sections import IRREGULAR, Sections

Vec = tuple[float, float, float]
STEP = 2.5
P = 100.0


def box(
    cells: tuple[int, int, int], keep: Callable[[int, int, int], bool] = lambda i, j, k: True
) -> tuple[dict[int, Vec], list[tuple[int, ...]]]:
    """The nodes and tetrahedra of the cubes of side ``STEP`` that ``keep`` keeps of a box of ``cells``, from the
    origin along x and centred on y and z."""
    nx, ny, nz = cells
    number: dict[tuple[int, int, int], int] = {}
    nodes: dict[int, Vec] = {}

    def node(i: int, j: int, k: int) -> int:
        if (i, j, k) not in number:
            number[(i, j, k)] = len(number) + 1
            nodes[number[(i, j, k)]] = (i * STEP, (j - ny / 2) * STEP, (k - nz / 2) * STEP)
        return number[(i, j, k)]

    tets: list[tuple[int, ...]] = []
    for i, j, k in itertools.product(range(nx), range(ny), range(nz)):
        if not keep(i, j, k):
            continue
        for order in itertools.permutations(range(3)):
            corner = [i, j, k]
            path = [node(*corner)]
            for axis in order:
                corner[axis] += 1
                path.append(node(*corner))
            tets.append(tuple(path))
    return nodes, tets


def face(nodes: dict[int, Vec], x: float) -> list[int]:
    return [tag for tag, point in nodes.items() if math.isclose(point[0], x, abs_tol=1e-9)]


def cantilever(nodes: dict[int, Vec], length: float) -> dict[int, Vec]:
    """``P`` down spread over the end at ``length``, balanced at the held end at x = 0 by an even lift and a linear
    push and pull that takes the moment ``P`` times ``length``."""
    root, tip = face(nodes, 0.0), face(nodes, length)
    lift = sum(nodes[tag][2] ** 2 for tag in root)
    forces = {tag: (0.0, 0.0, -P / len(tip)) for tag in tip}
    forces |= {tag: (-P * length * nodes[tag][2] / lift, 0.0, P / len(root)) for tag in root}
    return forces


def zone(nodes: dict[int, Vec], reach: float) -> frozenset[int]:
    """The nodes within ``reach`` of the held end at x = 0."""
    return frozenset(tag for tag, point in nodes.items() if point[0] <= reach + 1e-9)


def test_the_cut_nearest_a_cantilever_s_held_end_carries_its_beam_s_moment_and_shear_over_its_section() -> (
    None
):
    """A 40 mm beam of 10 by 10 mm under 100 N at its tip: the cut 0.625 mm from the held end carries M = P (L - x)
    and V = P, so M c / I with I = b h³ / 12 and c = h / 2, and 1.5 V / A, combined as von Mises."""
    nodes, tets = box((16, 4, 4))
    found = Sections(nodes, tets, cantilever(nodes, 40.0)).assess(1, zone(nodes, 5.0), 5.0)
    bending = P * (40.0 - 0.625) * 5.0 / (10.0 * 10.0**3 / 12)
    assert found["nominalMpa"] == pytest.approx(math.hypot(bending, math.sqrt(3) * 1.5 * P / 100.0), rel=1e-9)
    assert found["cut"] == {
        "axis": "x",
        "atMm": 0.625,
        "areaMm2": pytest.approx(100.0),
        "axialN": pytest.approx(0.0, abs=1e-9),
        "shearN": pytest.approx(P),
        "bendingNmm": pytest.approx(P * 39.375),
        "torsionNmm": pytest.approx(0.0, abs=1e-9),
    }
    assert found["cuts"] == 4 + 8 + 8


def test_a_notch_inside_the_zone_governs_with_its_net_section_s_stress() -> None:
    """The review's regression on the provider's side: a notch 2.5 mm deep cut from the top of the same beam between
    2.5 and 5 mm from the held end, wholly inside the 5 mm zone, which no node the solve reads lies in. The cut
    through it carries the beam's moment over the net section, 10 by 7.5 mm about its own centroid, 1.7 times the
    whole section's stress; the zone's governing stress is at least that."""
    nodes, tets = box((16, 4, 4), keep=lambda i, j, k: not (i == 1 and k == 3))
    found = Sections(nodes, tets, cantilever(nodes, 40.0)).assess(1, zone(nodes, 5.0), 5.0)
    net = P * (40.0 - 3.125) * 3.75 / (10.0 * 7.5**3 / 12)
    whole = P * (40.0 - 0.625) * 5.0 / (10.0 * 10.0**3 / 12)
    assert net > 1.6 * whole
    assert found["nominalMpa"] >= math.hypot(net, math.sqrt(3) * 1.5 * P / 75.0)


def test_a_leg_beside_a_hole_is_judged_as_though_it_carried_all_of_either_body_s_forces() -> None:
    """A ring, 40 by 40 mm with a 20 mm square hole, 5 mm thick, held on its bottom face and pulled down by its top
    one, with a 20 mm zone: a cut across z through the hole meets both legs, and each body on either side is bound by
    both, so no force fixes the split. Each leg is judged as though it carried all of the 100 N, twice its share."""
    nodes, tets = box((16, 2, 16), keep=lambda i, j, k: not (4 <= i < 12 and 4 <= k < 12))
    bottom = [tag for tag, point in nodes.items() if math.isclose(point[2], -20.0)]
    top = [tag for tag, point in nodes.items() if math.isclose(point[2], 20.0)]
    forces = {tag: (0.0, 0.0, P / len(bottom)) for tag in bottom} | {
        tag: (0.0, 0.0, -P / len(top)) for tag in top
    }
    held = frozenset(tag for tag, point in nodes.items() if point[2] <= 0.0)
    found = Sections(nodes, tets, forces).assess(1, held, 20.0)
    assert "unassessed" not in found, found
    assert found["nominalMpa"] >= P / (10.0 * 5.0)


def twisted(nodes: dict[int, Vec], length: float, torque: float) -> dict[int, Vec]:
    """A twist ``torque`` about x at the end at ``length``, as forces round the section's centroid, balanced at the
    held end."""
    forces: dict[int, Vec] = {}
    for x, sign in ((length, 1.0), (0.0, -1.0)):
        tags = face(nodes, x)
        cy = sum(nodes[tag][1] for tag in tags) / len(tags)
        cz = sum(nodes[tag][2] for tag in tags) / len(tags)
        polar = sum((nodes[tag][1] - cy) ** 2 + (nodes[tag][2] - cz) ** 2 for tag in tags)
        for tag in tags:
            y, z = nodes[tag][1] - cy, nodes[tag][2] - cz
            forces[tag] = (0.0, -sign * torque * z / polar, sign * torque * y / polar)
    return forces


def test_a_twisted_square_section_is_judged_above_saint_venant_s_peak_shear() -> None:
    """A 10 mm square bar twisted by 1000 N mm: Saint-Venant's peak shear is T / (0.208 a³), 4.81 MPa, and the
    bound gives more."""
    nodes, tets = box((8, 4, 4))
    found = Sections(nodes, tets, twisted(nodes, 20.0, 1000.0)).assess(1, zone(nodes, 5.0), 5.0)
    assert "unassessed" not in found, found
    assert found["nominalMpa"] >= math.sqrt(3) * 1000.0 / (0.208 * 10.0**3)


def test_a_twisted_thin_open_section_is_judged_above_its_thin_wall_peak_shear() -> None:
    """A bar of a plus-shaped section, 10 mm across with arms 2.5 mm thick, twisted by 1000 N mm: a thin open wall's
    peak shear is about 3 T / (A t), 27 MPa, far above the polar estimate's 13 MPa, and the bound gives more."""
    nodes, tets = box((8, 4, 4), keep=lambda i, j, k: j == 1 or k == 1)
    found = Sections(nodes, tets, twisted(nodes, 20.0, 1000.0)).assess(1, zone(nodes, 5.0), 5.0)
    assert "unassessed" not in found, found
    assert found["nominalMpa"] >= math.sqrt(3) * 3 * 1000.0 / (43.75 * 2.5)


def test_a_zone_no_cut_meets_isn_t_judged() -> None:
    nodes, tets = box((4, 2, 2))
    found = Sections(nodes, tets, cantilever(nodes, 10.0)).assess(1, frozenset(), 5.0)
    assert found == {"group": 1, "cuts": 0, "unassessed": IRREGULAR}
