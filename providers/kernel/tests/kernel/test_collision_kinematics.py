# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The collision model, the joint kinematics and the sweep fixtures of the build123d lock (design-v8.7 §6 Motion
sweeps; §14 M3.19; OA-18, C-02, C-26, C-57, K-6).

`task kernel-test -- build123d providers/kernel/tests/kernel/test_collision_kinematics.py` runs it in the environment
built from kernel-build123d's test lock: python-fcl and pin are in that lock only. M3.3b's fit, overlap, embedded,
void and nested interference cases are ``test_inspect.py``'s, which run there through FCL's pair order with their
literal results unchanged."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import math
import os
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from repo_support import CHECKOUT

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="python-fcl and pin are in the build123d environment only",
)

REPO = CHECKOUT
FIXTURES = REPO / "tests" / "fixtures"
MANIFEST = REPO / "providers" / "kernel" / "manifests" / "kernel-build123d.toml"
BRACKET = REPO / "research" / "drawing-layer" / "drawing_layer" / "bracket.py"
IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def _translation(x: float, y: float = 0.0, z: float = 0.0) -> tuple[float, ...]:
    return (1.0, 0.0, 0.0, x, 0.0, 1.0, 0.0, y, 0.0, 0.0, 1.0, z, 0.0, 0.0, 0.0, 1.0)


def _about_x(degrees: float) -> tuple[float, ...]:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return (1.0, 0.0, 0.0, 0.0, 0.0, c, -s, 0.0, 0.0, s, c, 0.0, 0.0, 0.0, 0.0, 1.0)


def _apply(matrix: Sequence[float], point: Sequence[float]) -> tuple[float, float, float]:
    return tuple(
        sum(matrix[4 * row + k] * point[k] for k in range(3)) + matrix[4 * row + 3] for row in range(3)
    )  # type: ignore[return-value]


def _rotation_error_rad(one: Sequence[float], other: Sequence[float]) -> float:
    """The angle of the rotation that takes ``one``'s 3x3 block to ``other``'s, as the atan2 of its sine and cosine
    parts: an acos of the trace rounds an error of 1e-8 rad to 0, and this keeps it."""
    m = [[sum(one[4 * k + i] * other[4 * k + j] for k in range(3)) for j in range(3)] for i in range(3)]
    sine = math.hypot(m[2][1] - m[1][2], m[0][2] - m[2][0], m[1][0] - m[0][1]) / 2.0
    return math.atan2(sine, (m[0][0] + m[1][1] + m[2][2] - 1.0) / 2.0)


def _offset_mm(one: Sequence[float], other: Sequence[float]) -> float:
    """The Euclidean distance between the two placements' translations."""
    return math.dist([one[i] for i in (3, 7, 11)], [other[i] for i in (3, 7, 11)])


def _turned(
    point: Sequence[float], origin: Sequence[float], axis: Sequence[float], degrees: float
) -> list[float]:
    """``point`` turned by ``degrees`` about the line through ``origin`` along the unit ``axis`` (Rodrigues)."""
    v = [point[i] - origin[i] for i in range(3)]
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    cross = (
        axis[1] * v[2] - axis[2] * v[1],
        axis[2] * v[0] - axis[0] * v[2],
        axis[0] * v[1] - axis[1] * v[0],
    )
    dot = sum(axis[i] * v[i] for i in range(3))
    return [origin[i] + v[i] * c + cross[i] * s + axis[i] * dot * (1 - c) for i in range(3)]


def _joints(fixture: str) -> dict[str, Any]:
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_core.project.assembly import load_assembly

    loaded = load_assembly(FIXTURES / fixture)
    assert loaded.document is not None, loaded.findings
    return {ident: ProjectJoint.model_validate(each) for ident, each in loaded.document["joint"].items()}


def _composed(fixture: str) -> dict[str, tuple[float, ...]]:
    """Each occurrence's world placement as §2 composes it: the core's scene, the one the kernel exports."""
    from benchhand_core.kernel.scene import Built, load_scene

    built = load_scene(FIXTURES / fixture, fixture)
    assert isinstance(built, Built), built
    return {each.path: each.placement for each in built.instances}


def _kinematics(fixture: str) -> Any:
    from benchhand_kernel.kinematics import Kinematics

    return Kinematics(_joints(fixture), _composed(fixture))


def _part(fixture: str, pn: str) -> Any:
    """The part's shape, built from its model with the part record's ``[parameters]``."""
    from benchhand_kernel.adapters.build123d import load_shape

    folder = FIXTURES / fixture / "parts" / pn
    parameters = tomllib.loads((folder / "part.toml").read_text(encoding="utf-8")).get("parameters", {})
    return load_shape(folder / "model.py", parameters).wrapped


def _overlaps(one: Any, other: Any) -> list[float]:
    from benchhand_kernel import measure

    return [round(each.volume_mm3, 3) for each in measure.overlap_components(one, other)]


# The lock [C-26]


def test_the_build123d_environment_holds_build123d_0_14_python_fcl_and_pin_at_the_manifest_s_pins() -> None:
    import build123d
    import fcl
    import pinocchio

    dependencies = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["environment"]["dependencies"]

    assert {"build123d==0.14.0", "python-fcl==0.7.0.11", "pin==4.1.0"} <= set(dependencies)
    assert (build123d.__version__, importlib.metadata.version("python-fcl"), pinocchio.__version__) == (
        "0.14.0",
        "0.7.0.11",
        "4.1.0",
    )
    assert callable(fcl.distance)


def test_a_drawing_view_projection_of_the_study_bracket_brk_0001_runs_in_the_lock() -> None:
    """BRK-0001 is the drawing spike's study L-bracket (`research/drawing-layer`), modelled by its own file: the
    front view shows the 40 x 30 outline with the Ø6 hole hidden, and the top view the 40 x 20 flange with the hole."""
    import build123d as bd

    spec = importlib.util.spec_from_file_location("study_bracket", BRACKET)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    part = module.build_bracket()

    front_visible, front_hidden = part.drawing_view((0, -1000, 0), up=(0, 0, 1), look_at=(0, 0, 0))
    top_visible, top_hidden = part.drawing_view((0, 0, 1000), up=(0, 1, 0), look_at=(0, 0, 0))
    front, top = (
        bd.Compound(list(front_visible)).bounding_box(),
        bd.Compound(list(top_visible)).bounding_box(),
    )

    assert (front.size.X, front.size.Y) == pytest.approx((40.0, 30.0), abs=1e-6)
    assert [str(edge.geom_type) for edge in front_hidden] == ["GeomType.LINE", "GeomType.LINE"]
    assert (top.size.X, top.size.Y) == pytest.approx((40.0, 20.0), abs=1e-6)
    assert [round(edge.radius, 6) for edge in top_visible if edge.geom_type == bd.GeomType.CIRCLE] == [3.0]
    assert list(top_hidden) == []


# Kinematics [E]


@pytest.mark.parametrize("fixture", ["lamp-fdm", "hinge-sweep"])
def test_pinocchio_places_every_occurrence_at_nominal_where_the_composed_transform_does(fixture: str) -> None:
    composed = _composed(fixture)
    placed = _kinematics(fixture).placements()

    assert sorted(placed) == sorted(composed)
    for path, matrix in composed.items():
        assert _offset_mm(placed[path], matrix) <= 1e-9, path
        assert _rotation_error_rad(placed[path], matrix) <= 1e-9, path


def test_at_nominal_plus_30_degrees_the_hinge_plate_s_corner_lies_where_a_rotation_about_the_axis_puts_it() -> (
    None
):
    """The moving plate's corner (15, 40, 0) in its own frame. The axis is the fixed plate's +X through its origin,
    placed in the world at (100, 50, 20) and turned 30 deg about +Z; Rodrigues' formula turns the nominal corner."""
    composed = _composed("hinge-sweep")
    corner = _apply(composed["moving"], (15.0, 40.0, 0.0))
    origin = _apply(composed["fixed"], (0.0, 0.0, 0.0))
    axis = tuple(_apply(composed["fixed"], (1.0, 0.0, 0.0))[i] - origin[i] for i in range(3))

    placed = _kinematics("hinge-sweep").placements({"j-001": 30.0})

    assert math.dist(_apply(placed["moving"], (15.0, 40.0, 0.0)), _turned(corner, origin, axis, 30.0)) <= 1e-9
    assert placed["fixed"] == composed["fixed"]


def test_at_nominal_plus_30_degrees_pinocchio_puts_the_hinge_plate_s_corner_where_the_viewer_s_slider_does() -> (
    None
):
    """The point the viewer's joint playback puts the corner at for j-001 at 30 deg (design-v8.8 M6.3b;
    packages/benchhand-core/tests/viewer/test_viewer.py, ``CORNER_AT``): (100 - 2.5 sqrt 3, 87.5, 40) mm."""
    placed = _kinematics("hinge-sweep").placements({"j-001": 30.0})

    assert math.dist(_apply(placed["moving"], (15.0, 40.0, 0.0)), (95.66987298107781, 87.5, 40.0)) <= 1e-9


@dataclass(frozen=True)
class _Swept:
    """A fixture's j-001 re-authored at ``origin`` and ``axis``, in the parent's frame, with ``nominal``, and moved to
    ``value``: ``child`` rides on it, ``still`` on nothing."""

    fixture: str
    child: str
    still: str
    origin: tuple[float, float, float]
    axis: tuple[float, float, float]
    nominal: float
    value: float


@pytest.mark.parametrize(
    "case",
    [
        _Swept("hinge-sweep", "moving", "stop-block", (5.0, -2.0, 3.0), (1.0, 1.0, 0.0), 20.0, 50.0),
        _Swept("slider-sweep", "carriage", "end-stop", (3.0, 4.0, -1.0), (1.0, 0.0, 1.0), 5.0, 25.0),
    ],
    ids=["revolute", "prismatic"],
)
def test_a_joint_with_a_nonzero_nominal_and_origin_moves_its_child_by_the_value_less_the_nominal(
    case: _Swept,
) -> None:
    """The composed transform is the pose at ``nominal``. A point of the child turns about, or slides along, the axis
    through ``origin``, both in the parent's frame, by ``value - nominal``; at nominal nothing moves."""
    from benchhand_kernel.kinematics import Kinematics

    composed = _composed(case.fixture)
    joints = _joints(case.fixture)
    parent = joints["j-001"].parent
    joints["j-001"] = joints["j-001"].model_copy(
        update={"origin": list(case.origin), "axis": list(case.axis), "nominal": case.nominal}
    )
    kinematics = Kinematics(joints, composed)
    unit = [each / math.hypot(*case.axis) for each in case.axis]
    origin = _apply(composed[parent], case.origin)
    tip = _apply(composed[parent], [case.origin[i] + unit[i] for i in range(3)])
    direction = [tip[i] - origin[i] for i in range(3)]
    point = (1.0, 2.0, 3.0)
    before, travel = _apply(composed[case.child], point), case.value - case.nominal
    if joints["j-001"].type.value == "revolute":
        expected = _turned(before, origin, direction, travel)
    else:
        expected = [before[i] + direction[i] * travel for i in range(3)]

    at_nominal, moved = kinematics.placements(), kinematics.placements({"j-001": case.value})

    assert max(_offset_mm(at_nominal[path], composed[path]) for path in composed) <= 1e-9
    assert max(_rotation_error_rad(at_nominal[path], composed[path]) for path in composed) <= 1e-9
    assert math.dist(_apply(moved[case.child], point), expected) <= 1e-9
    assert moved[case.still] == composed[case.still]


def test_the_slider_s_carriage_moves_along_the_rail_s_axis_by_its_value_in_mm() -> None:
    composed = _composed("slider-sweep")
    placed = _kinematics("slider-sweep").placements({"j-001": 20.0})

    assert [placed["carriage"][i] - composed["carriage"][i] for i in (3, 7, 11)] == pytest.approx(
        [20.0, 0.0, 0.0], abs=1e-12
    )
    assert placed["end-stop"] == composed["end-stop"]


def test_what_moves_with_a_joint_includes_the_parts_fixed_to_its_child() -> None:
    """The lamp's head tilt carries the head and, through fixed joints j-008 and j-009, its bushing and insert."""
    kinematics = _kinematics("lamp-fdm")

    assert kinematics.moving("j-003") == {"head", "head-bushing", "head-insert"}
    assert _kinematics("hinge-sweep").moving("j-001") == {"moving"}


def test_a_joint_table_the_model_cannot_be_built_from_is_refused_by_name() -> None:
    from benchhand_kernel.kinematics import Kinematics, KinematicsError

    joints, composed = _joints("hinge-sweep"), _composed("hinge-sweep")
    twin = joints["j-001"].model_copy(update={"parent": "stop-block"})
    unplaced = joints["j-001"].model_copy(update={"parent": "hinge-pin"})

    with pytest.raises(KinematicsError, match="joints j-001 and j-002 share the child moving"):
        Kinematics({**joints, "j-002": twin}, composed)
    with pytest.raises(KinematicsError, match="the parent of joint j-001, hinge-pin, names no occurrence"):
        Kinematics({"j-001": unplaced}, composed)
    with pytest.raises(KinematicsError, match="the model moves no joint j-009"):
        Kinematics(joints, composed).placements({"j-009": 1.0})


# Pair order [C-02, K-6]

CORPUS_GAPS = (0.05, 0.1, 0.5, 1.0)


def _corpus() -> dict[str, Any]:
    """A 10 mm cube at the origin, and a sphere, a cylinder and a torus, each built with its nearest point on +X."""
    import build123d as bd

    return {
        "cube": bd.Box(10, 10, 10).wrapped,
        "sphere": bd.Sphere(3).wrapped,
        "cylinder": bd.Cylinder(3, 8).wrapped,
        "torus": bd.Torus(4, 1).wrapped,
    }


def _clear_by(name: str, gap: float) -> tuple[float, ...]:
    """The placement that leaves ``gap`` between the cube's +X face, at x 5, and the part's nearest point."""
    reach = {"sphere": 3.0, "cylinder": 3.0, "torus": 5.0}[name]
    return _translation(5.0 + gap + reach)


def test_the_regression_corpus_0_05_to_1_mm_apart_gives_the_exact_results() -> None:
    """Every pair is apart: no overlap component, and the exact distance is the gap. The mesh distance is not
    checked against any bound: it orders pairs and credits no clearance [C-02, K-6]."""
    from benchhand_kernel import measure

    shapes = _corpus()
    for name in ("sphere", "cylinder", "torus"):
        for gap in CORPUS_GAPS:
            placed = measure.placed(shapes[name], _clear_by(name, gap))

            assert measure.overlap_components(shapes["cube"], placed) == [], (name, gap)
            assert measure.distance(shapes["cube"], placed) == pytest.approx(gap, abs=1e-6), (name, gap)


def test_fcl_orders_pairs_nearest_first_and_two_runs_give_the_same_order_and_distances() -> None:
    from benchhand_kernel import collision

    def run() -> tuple[list[tuple[str, str]], list[float]]:
        shapes = _corpus()
        model = collision.CollisionModel(shapes.__getitem__)
        where = {"cube": IDENTITY, "sphere": _clear_by("sphere", 1.0)}
        where |= {"cylinder": _clear_by("cylinder", 0.05), "torus": _clear_by("torus", 0.5)}
        pairs = [("cube", "sphere"), ("cube", "cylinder"), ("cube", "torus")]

        def apart(pair: tuple[str, str]) -> float:
            return model.mesh_distance(*((name, where[name]) for name in pair))

        return collision.nearest_first(pairs, apart), [apart(pair) for pair in pairs]

    first, second = run(), run()

    assert first[0] == [("cube", "cylinder"), ("cube", "torus"), ("cube", "sphere")]
    assert first == second


def test_fcl_never_clears_a_pair_a_solid_inside_another_has_a_positive_mesh_distance_and_its_whole_overlap() -> (
    None
):
    """A triangle distance can't prove two solids disjoint: the sphere inside the cube is 2 mm from its faces as
    meshes, more than 2δ, so a mesh bound less 2δ would credit it about 1.9 mm of clearance. The exact Boolean decides,
    and gives its whole volume."""
    from benchhand_kernel import collision

    shapes = _corpus()
    model = collision.CollisionModel(shapes.__getitem__)
    mesh = model.mesh_distance(("cube", IDENTITY), ("sphere", IDENTITY))

    assert mesh == pytest.approx(2.0, abs=0.06)
    assert mesh - 2 * model.deflection_mm > 1.8
    assert _overlaps(shapes["cube"], shapes["sphere"]) == [round(4 / 3 * math.pi * 27, 3)]


def test_a_tessellation_records_its_deflection_and_two_runs_give_the_same_mesh() -> None:
    from benchhand_kernel import collision

    first, second = (collision.tessellate(_corpus()["torus"]) for _ in range(2))

    assert first.deflection_mm == collision.DEFLECTION_MM == 0.05
    assert first == second
    assert len(first.triangles) > 0


# The sweep fixtures [C-57]


def test_hinge_sweep_s_moving_plate_meets_the_stop_block_at_60_degrees() -> None:
    """Apart at 59 deg, touching with no overlap at 60.0 deg, overlapping at 61 deg; the pin and the bushing keep
    their intended 0.01 mm overlap, inside the fit region, at every pose."""
    from benchhand_kernel import measure

    fixed, moving, block = (_part("hinge-sweep", pn) for pn in ("HSW-0001", "HSW-0002", "HSW-0003"))
    at = {angle: measure.placed(moving, _about_x(angle)) for angle in (59.0, 60.0, 61.0)}

    assert measure.distance(at[59.0], block) == pytest.approx(0.349, abs=1e-3)
    assert (measure.distance(at[60.0], block), _overlaps(at[60.0], block)) == (
        pytest.approx(0.0, abs=1e-7),
        [],
    )
    assert _overlaps(at[61.0], block) == [2.873]
    assert [_overlaps(at[angle], fixed) for angle in (59.0, 61.0)] == [[2.507], [2.507]]


def test_hinge_sweep_lug_s_lug_meets_the_stop_only_between_the_samples_at_30_and_31_degrees() -> None:
    from benchhand_kernel import measure

    fixed, moving = (_part("hinge-sweep-lug", pn) for pn in ("HSW-0001", "HSW-0002"))

    found = {angle: _overlaps(measure.placed(moving, _about_x(angle)), fixed) for angle in (30.0, 30.5, 31.0)}

    assert found == {30.0: [2.507], 30.5: [2.507, 0.275], 31.0: [2.507]}


def test_slider_sweep_s_carriage_meets_the_end_stop_after_20_mm() -> None:
    from benchhand_kernel import measure

    rail, carriage, stop = (_part("slider-sweep", pn) for pn in ("SLD-0001", "SLD-0002", "SLD-0003"))
    at = {travel: measure.placed(carriage, _translation(travel)) for travel in (19.0, 20.0, 21.0)}

    assert measure.distance(at[19.0], stop) == pytest.approx(1.0, abs=1e-9)
    assert (measure.distance(at[20.0], stop), _overlaps(at[20.0], stop)) == (pytest.approx(0.0, abs=1e-9), [])
    assert _overlaps(at[21.0], stop) == [32.0]
    assert _overlaps(at[21.0], rail) == [7.992]
