# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tree that the document of a scene is expected to read back as (design-v8.7 §22, M4.18a)."""

from __future__ import annotations

import math
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportInput
from benchhand_core.freecad.document_tree import DocumentTreeError, expected_document_tree

COMMIT = "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def occurrence(id_: str, **fields: Any) -> dict[str, Any]:
    return {"id": id_, "at": [0, 0, 0], "rot": {"axis": [0, 0, 1], "deg": 0}, "role": "product"} | fields


def scene(**fields: Any) -> CadAppDocumentExportInput:
    body: dict[str, Any] = {
        "project": "lamp-fdm",
        "version": {"name": "0.1.0", "commit": COMMIT},
        "parts": [
            {
                "pn": "LMP-0001",
                "title": "Base plate and pivot boss",
                "supply": "make",
                "material": {"name": "PETG", "density_g_cm3": 1.27},
                "step": "/work/LMP-0001.step",
            },
            {"pn": "LMP-0004", "title": "Lamp head", "supply": "buy", "step": "/work/LMP-0004.step"},
        ],
        "subassemblies": [
            {"id": "arm_sub", "title": "Arm"},
            {"id": "elbow_sub", "title": "Elbow", "parent": "arm_sub"},
        ],
        "occurrences": [
            occurrence("base", pn="LMP-0001"),
            occurrence("arm", sub="arm_sub", at=[160, -11.005, 40], rot={"axis": [1, 0, 0], "deg": 90}),
            occurrence("head", pn="LMP-0004", parent="arm_sub"),
            occurrence("elbow", sub="elbow_sub", parent="arm_sub"),
            occurrence("cap", pn="LMP-0004", parent="elbow_sub"),
        ],
        "joints": [],
    }
    return CadAppDocumentExportInput.model_validate(body | fields)


def rows() -> list[tuple[str, str, str | None]]:
    tree = expected_document_tree(scene()).model_dump(mode="json", by_alias=True, exclude_unset=True)
    return [(each["label"], each["typeId"], each["parent"]) for each in tree["objects"]]


def test_the_tree_holds_the_assembly_the_parts_the_subassemblies_and_a_link_per_occurrence() -> None:
    assert rows() == [
        ("Assembly", "Assembly::AssemblyObject", None),
        ("LMP-0001 Base plate and pivot boss", "App::Part", None),
        ("LMP-0001 solid", "Part::Feature", "LMP-0001 Base plate and pivot boss"),
        ("LMP-0004 Lamp head", "App::Part", None),
        ("LMP-0004 solid", "Part::Feature", "LMP-0004 Lamp head"),
        ("arm", "App::Link", "Assembly"),
        ("arm_sub Arm", "Assembly::AssemblyObject", "Assembly"),
        ("base", "App::Link", "Assembly"),
        ("cap", "App::Link", "elbow_sub Elbow"),
        ("elbow", "App::Link", "arm_sub Arm"),
        ("elbow_sub Elbow", "Assembly::AssemblyObject", "arm_sub Arm"),
        ("head", "App::Link", "arm_sub Arm"),
    ]


def test_the_document_is_labelled_with_the_project_and_stamped_draft() -> None:
    tree = expected_document_tree(scene()).model_dump(mode="json", by_alias=True, exclude_unset=True)

    assert tree["label"] == "lamp-fdm"
    assert tree["meta"] == {
        "version": "0.1.0",
        "versionCommit": COMMIT,
        "status": "DRAFT",
        "createdBy": "benchhand",
        "comment": "DRAFT, NOT APPROVED",
    }


def test_a_link_names_the_app_part_of_its_part_or_the_assembly_of_its_subassembly() -> None:
    tree = expected_document_tree(scene()).model_dump(mode="json", by_alias=True, exclude_unset=True)
    linked = {
        each["label"]: each["properties"]["LinkedObject"]
        for each in tree["objects"]
        if each["typeId"] == "App::Link"
    }

    assert linked == {
        "arm": "arm_sub Arm",
        "base": "LMP-0001 Base plate and pivot boss",
        "cap": "LMP-0004 Lamp head",
        "elbow": "elbow_sub Elbow",
        "head": "LMP-0004 Lamp head",
    }


def test_a_link_sits_at_its_at_and_rot_as_a_row_major_matrix() -> None:
    tree = expected_document_tree(scene()).model_dump(mode="json", by_alias=True, exclude_unset=True)
    placement = {
        each["label"]: each["properties"]["Placement"]
        for each in tree["objects"]
        if each["typeId"] == "App::Link"
    }

    assert placement["base"] == IDENTITY
    assert placement["arm"] == pytest.approx(
        [1, 0, 0, 160, 0, 0, -1, -11.005, 0, 1, 0, 40, 0, 0, 0, 1], abs=1e-12
    )


def test_a_rotation_about_an_axis_that_is_not_a_unit_vector_turns_by_the_same_angle() -> None:
    body = scene().model_dump(mode="json", by_alias=True, exclude_unset=True)
    body["occurrences"][0]["rot"] = {"axis": [0, 0, 5], "deg": 90}
    tree = expected_document_tree(CadAppDocumentExportInput.model_validate(body))
    base = next(
        each
        for each in tree.model_dump(mode="json", by_alias=True, exclude_unset=True)["objects"]
        if each["label"] == "base"
    )

    assert base["properties"]["Placement"][:3] == pytest.approx([math.cos(math.pi / 2), -1, 0], abs=1e-12)


def test_only_a_solid_with_a_material_has_one_and_only_a_link_has_a_placement() -> None:
    tree = expected_document_tree(scene()).model_dump(mode="json", by_alias=True, exclude_unset=True)
    properties = {each["label"]: each["properties"] for each in tree["objects"]}

    assert properties["LMP-0001 solid"] == {
        "Visibility": True,
        "Material": {"name": "PETG", "density_g_cm3": 1.27},
    }
    assert properties["LMP-0004 solid"] == {"Visibility": True}
    assert properties["LMP-0001 Base plate and pivot boss"] == {"Visibility": False}
    assert properties["Assembly"] == {"Visibility": True}


@pytest.mark.parametrize(
    ("change", "mentions"),
    [
        ({"occurrences": [occurrence("base", pn="NOT-0001")]}, "NOT-0001"),
        ({"occurrences": [occurrence("base", sub="ghost_sub")]}, "ghost_sub"),
        ({"occurrences": [occurrence("base", pn="LMP-0001", parent="ghost_sub")]}, "ghost_sub"),
        ({"subassemblies": [{"id": "arm_sub", "title": "Arm", "parent": "ghost_sub"}]}, "ghost_sub"),
        (
            {"occurrences": [occurrence("base", pn="LMP-0001", rot={"axis": [0, 0, 0], "deg": 0})]},
            "no axis",
        ),
    ],
)
def test_a_scene_that_refers_to_what_it_doesnt_list_or_turns_about_no_axis_has_no_tree(
    change: dict[str, Any], mentions: str
) -> None:
    with pytest.raises(DocumentTreeError, match=mentions):
        expected_document_tree(scene(**change))
