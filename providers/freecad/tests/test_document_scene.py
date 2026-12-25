# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the ``cad-app/document-export`` hook refuses of a scene before any job starts (design-v8.7 §22, M4.18a)."""

from __future__ import annotations

import re
from typing import Any

import pytest
from benchhand_cad_app_freecad.hooks.document_scene import MAX_NESTING, MAX_PATHS, scene_problem
from benchhand_cad_app_freecad.runner import RESULT_MAX_BYTES
from benchhand_contracts import kernel_tree_limits
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.rules.assembly import MAX_OCCURRENCES


def occurrence(id_: str, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"} | fields


def scene(**fields: Any) -> dict[str, Any]:
    return {
        "project": "lamp-fdm",
        "version": {"name": "0.1.0", "commit": "0" * 40},
        "parts": [
            {"pn": "LMP-0001", "title": "Base", "supply": "make", "step": "/work/a.step"},
            {"pn": "LMP-0002", "title": "Arm", "supply": "make", "step": "/work/b.step"},
        ],
        "subassemblies": [
            {"id": "arm_sub", "title": "Arm"},
            {"id": "elbow_sub", "title": "E", "parent": "arm_sub"},
        ],
        "occurrences": [
            occurrence("base", pn="LMP-0001"),
            occurrence("arm", sub="arm_sub"),
            occurrence("pin", pn="LMP-0002", parent="elbow_sub"),
        ],
        "joints": [],
    } | fields


def test_a_scene_whose_references_all_name_what_it_lists_is_buildable() -> None:
    assert scene_problem(scene()) is None


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"parts": [scene()["parts"][0], scene()["parts"][0]]}, "part number LMP-0001 twice"),
        ({"subassemblies": [{"id": "a", "title": "A"}, {"id": "a", "title": "B"}]}, "subassembly a twice"),
        (
            {"occurrences": [occurrence("x", pn="LMP-0001"), occurrence("x", pn="LMP-0002")]},
            "occurrence x twice",
        ),
        ({"occurrences": [occurrence("x", pn="NOPE-0001")]}, "x is of the part NOPE-0001"),
        ({"occurrences": [occurrence("x", sub="nope_sub")]}, "x is of the subassembly nope_sub"),
        ({"occurrences": [occurrence("x", pn="LMP-0001", parent="nope_sub")]}, "x sits in nope_sub"),
        ({"subassemblies": [{"id": "a", "title": "A", "parent": "nope_sub"}]}, "a sits in nope_sub"),
        (
            {"occurrences": [occurrence("x", pn="LMP-0001", rot={"axis": [0, 0, 0], "deg": 0})]},
            "x has no axis",
        ),
    ],
)
def test_a_scene_that_repeats_an_id_or_names_what_it_doesnt_list_is_described(
    change: dict[str, Any], says: str
) -> None:
    problem = scene_problem(scene(**change))

    assert problem is not None
    assert says in problem


@pytest.mark.parametrize(
    "change",
    [
        {
            "subassemblies": [
                {"id": "a", "title": "A", "parent": "b"},
                {"id": "b", "title": "B", "parent": "a"},
            ],
            "occurrences": [],
        },
        {"occurrences": [occurrence("x", sub="arm_sub", parent="arm_sub")]},
        {"occurrences": [occurrence("x", sub="arm_sub", parent="elbow_sub")]},
        {
            "subassemblies": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}],
            "occurrences": [occurrence("x", sub="b", parent="a"), occurrence("y", sub="a", parent="b")],
        },
    ],
)
def test_a_subassembly_that_contains_itself_has_no_finite_document(change: dict[str, Any]) -> None:
    problem = scene_problem(scene(**change))

    assert problem is not None
    assert re.search(r"contains? (itself|themselves)", problem)


def test_a_subassembly_placed_twice_in_different_holders_is_not_a_cycle() -> None:
    placed = scene(
        occurrences=[
            occurrence("a1", sub="elbow_sub"),
            occurrence("a2", sub="elbow_sub", parent="arm_sub"),
            occurrence("a3", sub="arm_sub"),
        ]
    )

    assert scene_problem(placed) is None


def test_a_subassembly_defined_under_one_it_is_placed_in_is_not_a_cycle() -> None:
    """``a`` sits under ``b``, an occurrence places ``a`` at the top and another places ``b`` inside ``a``: M3.3a's
    chain is ``root → a → b``, since a subassembly that an occurrence places has no implicit place under its parent."""
    chain = scene(
        subassemblies=[{"id": "a", "title": "A", "parent": "b"}, {"id": "b", "title": "B"}],
        occurrences=[occurrence("top-a", sub="a"), occurrence("in-a", sub="b", parent="a")],
    )

    assert scene_problem(chain) is None


def nested(depth: int) -> dict[str, Any]:
    """``depth`` subassemblies, each nested in the one before, and a part in the last."""
    ids = [f"s{level}" for level in range(depth)]
    return scene(
        subassemblies=[
            {"id": ident, "title": "S"} | ({"parent": ids[level - 1]} if level else {})
            for level, ident in enumerate(ids)
        ],
        occurrences=[occurrence("pin", pn="LMP-0001", parent=ids[-1])],
    )


def test_a_scene_nested_to_the_ceiling_is_built_and_one_level_deeper_is_refused_before_any_job() -> None:
    assert scene_problem(nested(MAX_NESTING)) is None

    problem = scene_problem(nested(MAX_NESTING + 1))

    assert problem is not None
    assert f"{MAX_NESTING + 1} levels deep" in problem


def fan_out() -> dict[str, Any]:
    """122 authored occurrences that expand to 7,322 paths: two of ``mid``, each placing ``leaf`` 60 times, whose 60
    parts each stay below FR-055's authored bound."""
    return scene(
        subassemblies=[{"id": "mid", "title": "M"}, {"id": "leaf", "title": "L"}],
        occurrences=[
            occurrence("m1", sub="mid"),
            occurrence("m2", sub="mid"),
            *(occurrence(f"l{index}", sub="leaf", parent="mid") for index in range(60)),
            *(occurrence(f"p{index}", pn="LMP-0001", parent="leaf") for index in range(60)),
        ],
    )


def test_a_small_scene_whose_subassemblies_expand_past_the_path_bound_is_refused_before_any_job() -> None:
    problem = scene_problem(fan_out())

    assert problem is not None
    assert "7,322 occurrence instance paths" in problem


def test_a_scene_whose_unplaced_subassemblies_expand_past_the_node_bound_is_refused_before_any_job() -> None:
    """One subassembly placed 40 times, with 1,000 unplaced ones in it: 40 paths and 40,041 nodes."""
    _, max_nodes = kernel_tree_limits()
    packed = scene(
        subassemblies=[{"id": "box", "title": "B"}]
        + [{"id": f"in{index}", "title": "I", "parent": "box"} for index in range(1000)],
        occurrences=[occurrence(f"b{index}", sub="box") for index in range(40)],
    )

    problem = scene_problem(packed)

    assert max_nodes < 40_041
    assert problem is not None
    assert "40,041 nodes" in problem


def test_the_hooks_bounds_are_the_cores() -> None:
    assert MAX_PATHS == MAX_OCCURRENCES
    assert MAX_NESTING == ENTRIES["assembly.max_depth"].ceiling


def joint(**fields: Any) -> dict[str, Any]:
    return {
        "id": "j-001",
        "type": "revolute",
        "parent": "arm/pin",
        "child": "base",
        "axis": [0, 0, 1],
        "origin": [0, 0, 0],
        "nominal": 0,
        "range": [-10, 10],
    } | fields


def test_a_joint_from_a_placed_subassembly_through_an_unplaced_one_is_buildable() -> None:
    """``arm/pin``: ``pin`` sits in ``elbow_sub``, which no occurrence places, in ``arm_sub``, which ``arm`` places."""
    assert scene_problem(scene(joints=[joint()])) is None


def test_a_joint_whose_two_ends_are_in_one_moving_part_is_refused_before_any_job() -> None:
    """PR #1263 review r1 (P0): FreeCAD's Assembly moves a reference's first object, ``arm`` for both
    ``arm/pin`` and ``arm``, so the joint would join that part to itself."""
    assert scene_problem(scene(joints=[joint(child="arm")])) == (
        "the joint j-001 joins arm/pin to arm, both in arm, the one part FreeCAD would move for each end"
    )


def test_a_joint_that_moves_an_instance_of_an_occurrence_placed_twice_is_refused_before_any_job() -> None:
    """PR #1263 review r1 (P0): ``arm_sub`` is placed twice, and only ``arm/pin`` is a joint's child. FreeCAD would
    move ``arm`` whole, and ``arm2/pin`` would keep no grounding of its own, so the hook refuses the scene."""
    twice = scene(occurrences=[*scene()["occurrences"], occurrence("arm2", sub="arm_sub")])

    assert scene_problem(twice | {"joints": [joint(parent="base", child="arm/pin")]}) == (
        "the joint j-001 moves arm/pin, inside arm, which FreeCAD moves and grounds whole: its other instances and "
        "the rest of it would move with it"
    )
    assert scene_problem(twice | {"joints": [joint(parent="arm2/pin", child="base")]}) is None


def deep_references(joints: int) -> dict[str, Any]:
    """``joints`` joints from ``arm/pin``, which runs through 99 unplaced subassemblies of 200-character titles."""
    ids = [f"s{level}" for level in range(100)]
    return scene(
        subassemblies=[
            {"id": ident, "title": "T" * 200} | ({"parent": ids[level - 1]} if level else {})
            for level, ident in enumerate(ids)
        ],
        occurrences=[
            occurrence("base", pn="LMP-0001"),
            occurrence("arm", sub="s0"),
            occurrence("pin", pn="LMP-0002", parent="s99"),
        ],
        joints=[joint(id=f"j-{number:04}") for number in range(joints)],
    )


def test_joints_whose_references_alone_pass_a_jobs_result_are_refused_before_any_job() -> None:
    """PR #1263 review r1 (P2): 1,000 joints of a path through 99 Assemblies of 205-character Labels read back as
    over 20 MB of ``Reference1`` alone, past the 16 MiB the runner reads of a job's result."""
    assert scene_problem(deep_references(100)) is None

    problem = scene_problem(deep_references(1000))

    assert problem is not None
    assert problem.startswith("the joints' references would read back as at least 20,")
    assert problem.endswith(f"past the {RESULT_MAX_BYTES:,} bytes of a job's result")


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"parent": "pin"}, "the joint j-001 names pin, which isn't an instance of the scene"),
        ({"child": "base/pin"}, "the joint j-001 names base/pin, which isn't an instance of the scene"),
        ({"parent": "nowhere"}, "the joint j-001 names nowhere, which isn't an instance of the scene"),
        ({"axis": [0, 0, 0]}, "the axis of the joint j-001 has no length"),
    ],
)
def test_a_joint_the_scene_cant_place_is_described_before_any_job(change: dict[str, Any], says: str) -> None:
    assert scene_problem(scene(joints=[joint(**change)])) == says


def test_two_joints_of_one_id_would_share_a_label() -> None:
    assert scene_problem(scene(joints=[joint(), joint()])) == (
        "the scene names the joint j-001 twice, so its objects would share a Label"
    )
