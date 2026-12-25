# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``Joints`` group of a document's expected tree (design-v8.7 §22, O26; M4.19, bead bhn-hdcaj.19).

The lamp's and the slider's scenes come from their fixtures through ``document_input``, as the build derives them.
"""

from __future__ import annotations

import math
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
)
from benchhand_core.freecad.document_input import document_input
from benchhand_core.freecad.document_joints import frame_matrix
from benchhand_core.freecad.document_tree import (
    DocumentTreeError,
    expected_document_tree,
    frame_turns_agree,
    frames_agree,
    tree_differences,
)
from benchhand_core.project.checks.loaded import load_project
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "tests" / "fixtures"
LAMP_FDM = FIXTURES / "lamp-fdm"
SLIDER_SWEEP = FIXTURES / "slider-sweep"
COMMIT = "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"
NO_LIMITS = {
    "EnableAngleMin": False,
    "EnableAngleMax": False,
    "EnableLengthMin": False,
    "EnableLengthMax": False,
    "AngleMin": 0.0,
    "AngleMax": 0.0,
    "LengthMin": 0.0,
    "LengthMax": 0.0,
}


def scene_of(source: Path) -> CadAppDocumentExportInput:
    pns = sorted(path.name for path in (source / "parts").iterdir() if path.is_dir())
    steps = {pn: Path(f"/job/step/{pn}.step") for pn in pns}
    found = document_input(load_project(source), source.name, ("0.1.0", COMMIT), steps)
    assert isinstance(found, CadAppDocumentExportInput), found
    return found


def tree_of(scene: CadAppDocumentExportInput) -> CadAppDocumentExportOutput:
    return expected_document_tree(scene, {part.pn: 1 for part in scene.parts}, structure_only=True)


def objects(tree: CadAppDocumentExportOutput) -> dict[str, dict[str, Any]]:
    dumped = tree.model_dump(mode="json", by_alias=True, exclude_unset=True)
    return {each["label"]: each for each in dumped["objects"]}


def lamp() -> dict[str, dict[str, Any]]:
    return objects(tree_of(scene_of(LAMP_FDM)))


def origin_and_z(frame: list[float]) -> tuple[list[float], list[float]]:
    return [frame[3], frame[7], frame[11]], [frame[2], frame[6], frame[10]]


def test_the_joints_group_holds_a_joint_per_joint_of_the_assembly_labelled_id_and_type_and_the_grounded_ones() -> (
    None
):
    joints = tomllib.loads((LAMP_FDM / "assembly.toml").read_text())["joint"]
    found = lamp()

    assert found["Joints"] == {
        "label": "Joints",
        "typeId": "Assembly::JointGroup",
        "parent": "Assembly",
        "properties": {"Visibility": True},
    }
    assert sorted(label for label, each in found.items() if each["parent"] == "Joints") == [
        "Grounded base",
        "Grounded upper-link",
        "j-003 revolute",
        "j-007 fixed",
        "j-008 fixed",
        "j-009 fixed",
    ]
    assert sorted(f"{ident} {joint['type']}" for ident, joint in joints.items()) == [
        "j-003 revolute",
        "j-007 fixed",
        "j-008 fixed",
        "j-009 fixed",
    ]


def test_the_revolute_joint_joins_lmp_0003_to_lmp_0004_within_its_range_and_at_its_origin_about_its_axis() -> (
    None
):
    found = lamp()
    joint = found["j-003 revolute"]["properties"]

    assert found["upper-link"]["properties"]["LinkedObject"].startswith("LMP-0003 ")
    assert found["head"]["properties"]["LinkedObject"].startswith("LMP-0004 ")
    assert found["j-003 revolute"]["typeId"] == "App::FeaturePython"
    assert (joint["JointType"], joint["Reference1"], joint["Reference2"]) == (
        "Revolute",
        ["upper-link"],
        ["head"],
    )
    assert {name: joint[name] for name in NO_LIMITS} == NO_LIMITS | {
        "EnableAngleMin": True,
        "EnableAngleMax": True,
        "AngleMin": -45.0,
        "AngleMax": 45.0,
    }
    assert (joint["Suppressed"], joint["Detach1"], joint["Detach2"]) == (False, True, True)
    for frame in (joint["Frame1"], joint["Frame2"]):
        assert origin_and_z(frame) == ([360.0, 0.0, 40.0], [0.0, 1.0, 0.0])


def test_each_fixed_joint_is_fixed_and_enables_no_limit() -> None:
    found = lamp()

    for label in ("j-007 fixed", "j-008 fixed", "j-009 fixed"):
        joint = found[label]["properties"]
        assert joint["JointType"] == "Fixed"
        assert {name: joint[name] for name in NO_LIMITS} == NO_LIMITS


def test_every_occurrence_that_no_joint_moves_and_no_other_has_one_grounded_joint() -> None:
    found = lamp()
    grounded = sorted(
        each["properties"]["ObjectToGround"]
        for each in found.values()
        if "ObjectToGround" in each["properties"]
    )

    assert grounded == ["base", "upper-link"]
    assert found["base"]["properties"]["LinkedObject"].startswith("LMP-0001 ")
    assert found["Grounded base"] == {
        "label": "Grounded base",
        "typeId": "App::FeaturePython",
        "parent": "Joints",
        "properties": {"Visibility": True, "ObjectToGround": "base"},
    }


def test_a_revolute_joint_off_its_nominal_takes_its_range_less_the_nominal(tmp_path: Path) -> None:
    source = Path(shutil.copytree(LAMP_FDM, tmp_path / "lamp-fdm"))
    assembly = source / "assembly.toml"
    text = assembly.read_text()
    head, joint, rest = text.partition("[joint.j-003]")
    edited = head + joint + rest.replace("nominal = 0", "nominal = 10", 1)
    assert edited != text
    assembly.write_text(edited)

    joint = objects(tree_of(scene_of(source)))["j-003 revolute"]["properties"]

    assert (joint["AngleMin"], joint["AngleMax"]) == (-55.0, 35.0)
    assert (joint["EnableAngleMin"], joint["EnableAngleMax"]) == (True, True)


def test_the_slider_is_a_slider_whose_lengths_are_its_range_less_its_nominal() -> None:
    found = objects(tree_of(scene_of(SLIDER_SWEEP)))
    joint = found["j-001 prismatic"]["properties"]

    assert (joint["JointType"], joint["Reference1"], joint["Reference2"]) == (
        "Slider",
        ["rail"],
        ["carriage"],
    )
    assert {name: joint[name] for name in NO_LIMITS} == NO_LIMITS | {
        "EnableLengthMin": True,
        "EnableLengthMax": True,
        "LengthMin": -20.0,
        "LengthMax": 30.0,
    }
    for frame in (joint["Frame1"], joint["Frame2"]):
        assert origin_and_z(frame) == (
            [10.0, -20.0, 5.0],
            [1.0, 0.0, 0.0],
        )  # the rail's ``at`` and the origin
    grounded = [
        each["properties"]["ObjectToGround"]
        for each in found.values()
        if "ObjectToGround" in each["properties"]
    ]
    assert sorted(grounded) == ["end-stop", "rail"]


def test_the_joints_move_no_link_from_the_pose_of_the_scene_without_them() -> None:
    """The document is not solved: each link's Placement is the one M4.18 gives the scene with no joints."""
    scene = scene_of(LAMP_FDM)
    with_joints = objects(tree_of(scene))
    without = objects(tree_of(scene.model_copy(update={"joints": []})))
    links = [label for label, each in with_joints.items() if each["typeId"] == "App::Link"]

    assert len(links) == len(scene.occurrences)
    assert all(with_joints[label] == without[label] for label in links)


def occurrence(id_: str, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"} | fields


def nested(extra: tuple[dict[str, Any], ...] = (), **joint: Any) -> CadAppDocumentExportInput:
    """``arm`` places ``arm_sub`` at [100, 0, 0], which places ``elbow`` and holds the unplaced ``rail_sub``, and the
    joint ``j-001`` runs from ``arm/elbow/cap`` to ``base``, changed by ``joint``; ``extra`` occurrences are added."""

    return CadAppDocumentExportInput.model_validate(
        {
            "project": "nested",
            "version": {"name": "0.1.0", "commit": COMMIT},
            "parts": [{"pn": "NST-0001", "title": "Block", "supply": "make", "step": "/job/NST-0001.step"}],
            "subassemblies": [
                {"id": "arm_sub", "title": "Arm"},
                {"id": "elbow_sub", "title": "Elbow", "parent": "arm_sub"},
                {"id": "rail_sub", "title": "Rail", "parent": "arm_sub"},
            ],
            "occurrences": [
                occurrence("base", pn="NST-0001"),
                occurrence("arm", sub="arm_sub", at=[100, 0, 0]),
                occurrence("head", pn="NST-0001", parent="arm_sub"),
                occurrence("elbow", sub="elbow_sub", parent="arm_sub"),
                occurrence("cap", pn="NST-0001", parent="elbow_sub"),
                occurrence("rail", pn="NST-0001", parent="rail_sub"),
                *extra,
            ],
            "joints": [
                {
                    "id": "j-001",
                    "type": "revolute",
                    "parent": "arm/elbow/cap",
                    "child": "base",
                    "axis": [0, 0, 2],
                    "origin": [1, 2, 3],
                    "nominal": 0,
                    "range": [-10, 10],
                }
                | joint
            ],
        }
    )


def test_a_reference_into_a_placed_subassembly_names_each_link_and_each_unplaced_assembly_on_its_way() -> (
    None
):
    """The joint's frames are its origin and axis in the frame of ``arm/elbow/cap``, which ``arm`` puts at
    [100, 0, 0]."""
    cap = objects(tree_of(nested()))["j-001 revolute"]["properties"]
    rail = objects(tree_of(nested(parent="arm/rail")))["j-001 revolute"]["properties"]

    assert (cap["Reference1"], cap["Reference2"]) == (["arm", "elbow", "cap"], ["base"])
    assert rail["Reference1"] == ["arm", "rail_sub Rail", "rail"]
    assert origin_and_z(cap["Frame2"]) == ([101.0, 2.0, 3.0], [0.0, 0.0, 1.0])


@pytest.mark.parametrize(
    ("joint", "why"),
    [
        ({"parent": "head"}, "names head, which isn't an instance"),
        ({"parent": "arm/cap"}, "names arm/cap, which isn't an instance"),
        ({"child": "base/head"}, "names base/head, which isn't an instance"),
        ({"parent": "nowhere"}, "names nowhere, which isn't an instance"),
        ({"axis": [0, 0, 0]}, "has no length"),
        (
            {"parent": "arm/head", "child": "arm/rail"},
            "joins arm/head to arm/rail, both in arm, the one part FreeCAD would move for each end",
        ),
        ({"parent": "base", "child": "base"}, "joins base to base, both in base"),
        ({"child": "arm"}, "joins arm/elbow/cap to arm, both in arm"),
        (
            {"parent": "base", "child": "arm/elbow/cap"},
            "moves arm/elbow/cap, inside arm, which FreeCAD moves and grounds whole",
        ),
    ],
)
def test_a_joint_the_scene_cant_place_gives_no_tree(joint: dict[str, Any], why: str) -> None:
    with pytest.raises(DocumentTreeError, match=why):
        tree_of(nested(**joint))


def turned(frame: list[float], axis: list[float], angle: float) -> list[float]:
    """``frame`` with its rotation turned by ``angle`` rad about the unit ``axis``, in world coordinates."""
    x, y, z = axis
    cos, sin, more = math.cos(angle), math.sin(angle), 1 - math.cos(angle)
    turn = [
        [cos + x * x * more, x * y * more - z * sin, x * z * more + y * sin],
        [y * x * more + z * sin, cos + y * y * more, y * z * more - x * sin],
        [z * x * more - y * sin, z * y * more + x * sin, cos + z * z * more],
    ]
    found = list(frame)
    for row in range(3):
        for column in range(3):
            found[row * 4 + column] = sum(turn[row][k] * frame[k * 4 + column] for k in range(3))
    return found


def moved(frame: list[float], by: list[float]) -> list[float]:
    found = list(frame)
    for row in range(3):
        found[row * 4 + 3] += by[row]
    return found


def test_a_frame_agrees_turned_about_its_axis_and_within_1e_9_mm_and_1e_9_rad_and_not_past() -> None:
    frame = lamp()["j-003 revolute"]["properties"]["Frame1"]
    diagonal = [1 / math.sqrt(3)] * 3

    assert frames_agree(frame, turned(frame, [0.0, 1.0, 0.0], 1.0))
    assert frames_agree(frame, turned(frame, [1.0, 0.0, 0.0], 0.9e-9))
    assert not frames_agree(frame, turned(frame, [1.0, 0.0, 0.0], 1.4e-9))
    assert frames_agree(frame, moved(frame, [0.9e-9 * each for each in diagonal]))
    assert not frames_agree(frame, moved(frame, [1.2e-9 * each for each in diagonal]))


def changed_tree(
    expected: CadAppDocumentExportOutput, label: str, **properties: Any
) -> CadAppDocumentExportOutput:
    """``expected`` with the properties of the object ``label`` updated by ``properties``, or one left out where
    its value is None."""
    dumped = expected.model_dump(mode="json", by_alias=True, exclude_unset=True)
    target = next(each for each in dumped["objects"] if each["label"] == label)
    target["properties"] = {
        name: value for name, value in (target["properties"] | properties).items() if value is not None
    }
    return CadAppDocumentExportOutput.model_validate(dumped)


def test_a_readback_whose_joint_frame_or_limit_differs_is_not_the_expected_tree() -> None:
    expected = tree_of(scene_of(LAMP_FDM))
    frame = objects(expected)["j-003 revolute"]["properties"]["Frame2"]

    def changed(**properties: Any) -> list[str]:
        return tree_differences(expected, changed_tree(expected, "j-003 revolute", **properties))

    assert changed(Frame2=turned(frame, [1.0, 0.0, 0.0], 1e-6)) == ["j-003 revolute"]
    assert changed(AngleMax=44.0) == ["j-003 revolute"]
    assert changed(Reference2=["head-insert"]) == ["j-003 revolute"]


def test_a_readback_whose_second_frame_alone_turns_about_its_own_axis_is_not_the_expected_tree() -> None:
    """PR #1263 review r1 (P1): FreeCAD measures a revolute joint's angle between its frames' X axes, so ``Frame2``
    turned 30° about its own +Z, the limits unchanged, moves the joint's zero by 30°. Each frame still puts the joint
    at its origin about its axis. Both frames turned together, with the marker at them, leave the zero where it was: the control."""
    expected = tree_of(scene_of(LAMP_FDM))
    joint = objects(expected)["j-003 revolute"]["properties"]
    axis = [0.0, 1.0, 0.0]
    alone = turned(joint["Frame2"], axis, math.radians(30))

    assert origin_and_z(joint["Frame2"])[1] == axis
    assert frames_agree(joint["Frame2"], alone)
    assert tree_differences(expected, changed_tree(expected, "j-003 revolute", Frame2=alone)) == [
        "j-003 revolute"
    ]
    both = {name: turned(joint[name], axis, math.radians(30)) for name in ("Frame1", "Frame2")}
    marker = objects(expected)["j-003 frame"]["properties"]["Placement"]
    together = changed_tree(expected, "j-003 revolute", **both)
    together = changed_tree(together, "j-003 frame", Placement=turned(marker, axis, math.radians(30)))
    assert tree_differences(expected, together) == []


def test_frames_turned_apart_by_0_9e_9_rad_agree_and_by_1_4e_9_rad_or_30_degrees_do_not() -> None:
    frame = lamp()["j-003 revolute"]["properties"]["Frame1"]
    axis = [0.0, 1.0, 0.0]

    assert frame_turns_agree((frame, frame), (frame, turned(frame, axis, 0.9e-9)))
    assert not frame_turns_agree((frame, frame), (frame, turned(frame, axis, 1.4e-9)))
    assert not frame_turns_agree((frame, frame), (frame, turned(frame, axis, math.radians(30))))
    assert frame_turns_agree((frame, frame), (turned(frame, axis, 1.0), turned(frame, axis, 1.0)))


@pytest.mark.parametrize(
    "properties",
    [{"Suppressed": True}, {"Detach1": False}, {"Detach2": False}, {"Suppressed": None}, {"Detach2": None}],
    ids=["suppressed", "frame-1-attached", "frame-2-attached", "no-suppressed", "no-detach-2"],
)
def test_a_readback_of_a_suppressed_joint_or_an_attached_frame_is_not_the_expected_tree(
    properties: dict[str, Any],
) -> None:
    """PR #1263 review r1 (P1): a suppressed joint keeps every other value and constrains nothing, and FreeCAD
    recomputes a frame that isn't detached from the reference's geometry, so each is a mismatch, as is a readback
    that doesn't say."""
    expected = tree_of(scene_of(LAMP_FDM))

    assert tree_differences(expected, changed_tree(expected, "j-003 revolute", **properties)) == [
        "j-003 revolute"
    ]


def moved_parent(root: Path) -> Path:
    """A copy of ``lamp-fdm`` whose ``upper-link``, ``j-003``'s parent, is at [10, 20, 30] turned +90° about +Z."""
    source = Path(shutil.copytree(LAMP_FDM, root / "lamp-fdm"))
    assembly = source / "assembly.toml"
    text = assembly.read_text()
    placed = '[occurrence.upper-link]\npn = "LMP-0003"\nparent = "arm_sub"\n'
    assert placed in text
    assembly.write_text(
        text.replace(placed, placed + "at = [10, 20, 30]\nrot = { axis = [0, 0, 1], deg = 90 }\n")
    )
    return source


def test_a_joints_frames_are_its_origin_and_axis_in_its_parents_frame_composed_with_the_parents_placement(
    tmp_path: Path,
) -> None:
    """PR #1263 review r1 (P0): the record gives ``origin`` and ``axis`` in the parent's frame. With ``upper-link`` at
    [10, 20, 30] turned +90° about +Z, ``j-003``'s [360, 0, 40] about [0, 1, 0] is [10, 380, 70] about [-1, 0, 0] in
    the world, and a readback of the frames at the record's raw values isn't the expected tree."""
    scene = scene_of(moved_parent(tmp_path))
    expected = tree_of(scene)
    joint = objects(expected)["j-003 revolute"]["properties"]

    for frame in (joint["Frame1"], joint["Frame2"]):
        origin, z = origin_and_z(frame)
        assert math.dist(origin, [10.0, 380.0, 70.0]) < 1e-9
        assert math.dist(z, [-1.0, 0.0, 0.0]) < 1e-12
    raw = frame_matrix([360, 0, 40], [0, 1, 0], "j-003")
    readback = changed_tree(expected, "j-003 revolute", Frame1=raw, Frame2=raw)
    assert tree_differences(expected, readback) == ["j-003 revolute"]


def test_a_joint_that_moves_one_instance_of_an_occurrence_placed_twice_has_no_tree() -> None:
    """PR #1263 review r1 (P0): with ``arm_sub`` placed by ``arm`` and ``arm2``, a joint whose child is ``arm/head``
    would leave ``arm2/head`` with no grounding of its own, so the scene has no tree. A joint from ``arm2/head``
    leaves every instance of ``head`` grounded alike, by its one grounded joint."""
    arm2 = (occurrence("arm2", sub="arm_sub", at=[0, 50, 0]),)

    with pytest.raises(
        DocumentTreeError, match="moves arm/head, inside arm, which FreeCAD moves and grounds"
    ):
        tree_of(nested(arm2, parent="base", child="arm/head"))
    found = objects(tree_of(nested(arm2, parent="arm2/head", child="base")))
    grounded = sorted(
        each["properties"]["ObjectToGround"]
        for each in found.values()
        if "ObjectToGround" in each["properties"]
    )
    assert grounded == ["arm", "arm2", "cap", "elbow", "head", "rail"]
