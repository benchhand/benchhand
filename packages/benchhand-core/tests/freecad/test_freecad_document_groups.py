# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The groups of a document's expected tree and its Label rule (design-v8.7 §22, O26, C-46; M4.20, bead bhn-hdcaj.20).

The lamps' scenes come from their fixtures through ``document_input``, as the build derives them.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportOutput
from benchhand_core.freecad.document_joints import frame_matrix
from benchhand_core.freecad.document_tree import (
    DocumentTreeError,
    LabelCollisionError,
    tree_differences,
)

from freecad.test_freecad_document_joints import (
    FIXTURES,
    LAMP_FDM,
    changed_tree,
    objects,
    scene_of,
    tree_of,
    turned,
)

LAMP_CNC_LINK = FIXTURES / "lamp-cnc-link"
GROUPS = ("Make", "Buy", "Existing")


def lamp(source: Path = LAMP_FDM) -> dict[str, dict[str, Any]]:
    return objects(tree_of(scene_of(source)))


def held_by(found: dict[str, dict[str, Any]], holder: str) -> list[str]:
    return sorted(label for label, each in found.items() if each["parent"] == holder)


def titled_solid(root: Path) -> Path:
    """A copy of ``lamp-fdm`` whose ``LMP-0004`` is titled ``solid``."""
    source = Path(shutil.copytree(LAMP_FDM, root / "lamp-fdm"))
    part = source / "parts" / "LMP-0004" / "part.toml"
    text = part.read_text()
    assert 'title = "Lamp head housing"' in text
    part.write_text(text.replace('title = "Lamp head housing"', 'title = "solid"'))
    return source


def test_the_lamps_make_buy_and_existing_groups_hold_its_app_parts_by_supply() -> None:
    found = lamp()

    assert {label: found[label] for label in GROUPS} == {
        label: {
            "label": label,
            "typeId": "App::DocumentObjectGroup",
            "parent": None,
            "properties": {"Visibility": True},
        }
        for label in GROUPS
    }
    assert {label: held_by(found, label) for label in GROUPS} == {
        "Make": ["LMP-0001 Base plate and pivot boss", "LMP-0004 Lamp head housing"],
        "Buy": [
            "LMP-0008 Bushing SPIROL CMPL 4 X 8 EK CL8000",
            "LMP-0009 Bushing SPIROL CMPL 4 X 6 EK CL8100",
            "LMP-0010 Heat-set insert M10x1 x 12.7 OD 12.6",
        ],
        "Existing": ["LMP-0003 Upper link"],
    }


def test_each_app_part_of_the_lamp_is_in_exactly_one_group_and_hidden() -> None:
    found = lamp()
    parts = {label: each for label, each in found.items() if each["typeId"] == "App::Part"}

    assert len(parts) == 6
    assert {label: (each["parent"], each["properties"]["Visibility"]) for label, each in parts.items()} == {
        "LMP-0001 Base plate and pivot boss": ("Make", False),
        "LMP-0003 Upper link": ("Existing", False),
        "LMP-0004 Lamp head housing": ("Make", False),
        "LMP-0008 Bushing SPIROL CMPL 4 X 8 EK CL8000": ("Buy", False),
        "LMP-0009 Bushing SPIROL CMPL 4 X 6 EK CL8100": ("Buy", False),
        "LMP-0010 Heat-set insert M10x1 x 12.7 OD 12.6": ("Buy", False),
    }
    assert sorted(label for group in GROUPS for label in held_by(found, group)) == sorted(parts)


def test_the_cnc_lamps_made_upper_link_is_in_make_and_its_existing_group_is_present_and_empty() -> None:
    found = lamp(LAMP_CNC_LINK)

    assert found["LMP-0003 Upper link"]["parent"] == "Make"
    assert found["Existing"]["typeId"] == "App::DocumentObjectGroup"
    assert held_by(found, "Existing") == []


def test_construction_holds_one_hidden_frame_per_joint_at_the_joints_frame_and_nothing_else() -> None:
    found = lamp()
    frames = held_by(found, "Construction")

    assert found["Construction"] == {
        "label": "Construction",
        "typeId": "App::DocumentObjectGroup",
        "parent": None,
        "properties": {"Visibility": False},
    }
    assert frames == ["j-003 frame", "j-007 frame", "j-008 frame", "j-009 frame"]
    assert all(found[label]["typeId"] == "App::Placement" for label in frames)
    assert all(found[label]["properties"].keys() == {"Visibility", "Placement"} for label in frames)
    assert all(found[label]["properties"]["Visibility"] is False for label in frames)
    assert found["j-003 frame"]["properties"]["Placement"] == frame_matrix([360, 0, 40], [0, 1, 0], "j-003")
    for frame, joint in zip(
        frames, ["j-003 revolute", "j-007 fixed", "j-008 fixed", "j-009 fixed"], strict=True
    ):
        assert found[frame]["properties"]["Placement"] == found[joint]["properties"]["Frame1"]


def test_every_label_of_the_lamps_tree_is_its_own_and_none_carries_a_suffix() -> None:
    labels = [each.label for each in tree_of(scene_of(LAMP_FDM)).objects]

    assert labels == [
        "Assembly",
        "Buy",
        "Construction",
        "Existing",
        "Grounded base",
        "Grounded upper-link",
        "Joints",
        "LMP-0001 Base plate and pivot boss",
        "LMP-0001 solid",
        "LMP-0003 Upper link",
        "LMP-0003 solid",
        "LMP-0004 Lamp head housing",
        "LMP-0004 solid",
        "LMP-0008 Bushing SPIROL CMPL 4 X 8 EK CL8000",
        "LMP-0008 solid",
        "LMP-0009 Bushing SPIROL CMPL 4 X 6 EK CL8100",
        "LMP-0009 solid",
        "LMP-0010 Heat-set insert M10x1 x 12.7 OD 12.6",
        "LMP-0010 solid",
        "Make",
        "arm_sub Arm subassembly (lower link, upper link, and head, with pins, bushing, insert, and rings)",
        "base",
        "base-bushing",
        "base_sub Base subassembly (base plate and pivot boss, its bushing)",
        "head",
        "head-bushing",
        "head-insert",
        "j-003 frame",
        "j-003 revolute",
        "j-007 fixed",
        "j-007 frame",
        "j-008 fixed",
        "j-008 frame",
        "j-009 fixed",
        "j-009 frame",
        "upper-link",
    ]


def test_a_part_titled_so_that_its_app_part_has_its_solids_label_has_no_tree_naming_both(
    tmp_path: Path,
) -> None:
    scene = scene_of(titled_solid(tmp_path))

    with pytest.raises(LabelCollisionError) as refused:
        tree_of(scene)

    assert isinstance(refused.value, DocumentTreeError)
    assert str(refused.value) == (
        "the App::Part in 'Make' and the Part::Feature in 'LMP-0004 solid' both have the Label 'LMP-0004 solid', "
        "which FreeCAD would give one of them with a suffix"
    )


def test_a_readback_with_an_app_part_outside_its_group_or_a_frame_moved_differs_in_that_object() -> None:
    """A construction frame turned about its +Z alone is no longer at its joint's frame (§22), and one moved is not
    either; the three turned together are covered in test_freecad_document_joints."""
    expected = tree_of(scene_of(LAMP_FDM))
    dumped = expected.model_dump(mode="json", by_alias=True, exclude_none=True)
    for each in dumped["objects"]:
        each.setdefault("parent", None)

    def changed(label: str, **fields: Any) -> CadAppDocumentExportOutput:
        objects_ = [each | fields if each["label"] == label else each for each in dumped["objects"]]
        return CadAppDocumentExportOutput.model_validate(dumped | {"objects": objects_})

    frame = frame_matrix([360, 0, 40], [0, 1, 0], "j-003")
    turned = [
        -frame[0],
        -frame[1],
        *frame[2:4],
        -frame[4],
        -frame[5],
        *frame[6:8],
        -frame[8],
        -frame[9],
        *frame[10:],
    ]
    moved = [*frame[:3], frame[3] + 1e-6, *frame[4:]]

    assert tree_differences(expected, CadAppDocumentExportOutput.model_validate(dumped)) == []
    assert tree_differences(expected, changed("LMP-0003 Upper link", parent="Make")) == [
        "LMP-0003 Upper link"
    ]
    assert tree_differences(expected, changed("LMP-0003 Upper link", parent=None)) == ["LMP-0003 Upper link"]
    turned_frame = {"Visibility": False, "Placement": turned}
    moved_frame = {"Visibility": False, "Placement": moved}
    shown_frame = {"Visibility": True, "Placement": frame}
    assert tree_differences(expected, changed("j-003 frame", properties=turned_frame)) == ["j-003 frame"]
    assert tree_differences(expected, changed("j-003 frame", properties=moved_frame)) == ["j-003 frame"]
    assert tree_differences(expected, changed("j-003 frame", properties=shown_frame)) == ["j-003 frame"]


def test_a_marker_is_at_its_joints_frames_within_1e_9_rad_and_a_shared_turn_of_all_three_is_the_same_tree() -> (
    None
):
    """PR #1273 review r1 (P1): the marker's full placement is compared with the read-back frames of its joint, so a
    marker turned about its +Z alone differs, 0.9e-9 rad is the same tree and 1.4e-9 is not. The joint that differs
    is named by itself: its marker is measured against frames that aren't the expected ones."""
    expected = tree_of(scene_of(LAMP_FDM))
    joint, marker = (
        objects(expected)["j-003 revolute"]["properties"],
        objects(expected)["j-003 frame"]["properties"],
    )
    axis = [0.0, 1.0, 0.0]

    def with_marker_turned(angle: float) -> CadAppDocumentExportOutput:
        return changed_tree(expected, "j-003 frame", Placement=turned(marker["Placement"], axis, angle))

    assert tree_differences(expected, with_marker_turned(0.9e-9)) == []
    assert tree_differences(expected, with_marker_turned(1.4e-9)) == ["j-003 frame"]
    assert tree_differences(expected, with_marker_turned(3.141592653589793)) == ["j-003 frame"]
    together = changed_tree(
        with_marker_turned(1.0),
        "j-003 revolute",
        **{name: turned(joint[name], axis, 1.0) for name in ("Frame1", "Frame2")},
    )
    assert tree_differences(expected, together) == []
