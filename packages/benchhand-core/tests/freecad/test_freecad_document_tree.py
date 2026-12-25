# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tree that the document of a scene is expected to read back as (design-v8.7 §22, M4.18a)."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import pytest
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
)
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_core.freecad.document_tree import (
    BOUND_BOX_TOLERANCE_MM,
    DocumentTreeError,
    MeasuredSolids,
    bound_boxes_agree,
    expected_document_tree,
    measured_solids,
    tree_differences,
)
from benchhand_core.kernel.scene import Built, build_scene

COMMIT = "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
SOLIDS = {"LMP-0001": 1, "LMP-0004": 1}
"""Each part's measured solid count (``PartBuildMetrics.solids``): one."""


def structure(
    body: CadAppDocumentExportInput, solids: dict[str, int], poses: dict[str, list[list[float]]] | None = None
) -> CadAppDocumentExportOutput:
    """The tree of a structure-only expectation: the tests of the tree's rows, labels, parents and placements need no
    box, and say so by name."""
    return expected_document_tree(body, solids, poses, structure_only=True)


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
            {"id": "rail_sub", "title": "Rail", "parent": "arm_sub"},
        ],
        "occurrences": [
            occurrence("base", pn="LMP-0001"),
            occurrence("arm", sub="arm_sub", at=[160, -11.005, 40], rot={"axis": [1, 0, 0], "deg": 90}),
            occurrence("head", pn="LMP-0004", parent="arm_sub"),
            occurrence("elbow", sub="elbow_sub", parent="arm_sub"),
            occurrence("cap", pn="LMP-0004", parent="elbow_sub"),
            occurrence("rail", pn="LMP-0001", parent="rail_sub", at=[0, 5, 0]),
        ],
        "joints": [],
    }
    return CadAppDocumentExportInput.model_validate(body | fields)


def rows() -> list[tuple[str, str, str | None]]:
    tree = structure(scene(), SOLIDS).model_dump(mode="json", by_alias=True, exclude_unset=True)
    return [(each["label"], each["typeId"], each["parent"]) for each in tree["objects"]]


def test_the_tree_holds_the_assembly_the_parts_the_subassemblies_a_link_per_occurrence_and_the_joints() -> (
    None
):
    """With no joint, every occurrence has a grounded joint (M4.19), and ``Construction`` holds nothing (M4.20)."""
    assert rows() == [
        ("Assembly", "Assembly::AssemblyObject", None),
        ("Buy", "App::DocumentObjectGroup", None),
        ("Construction", "App::DocumentObjectGroup", None),
        ("Existing", "App::DocumentObjectGroup", None),
        ("Grounded arm", "App::FeaturePython", "Joints"),
        ("Grounded base", "App::FeaturePython", "Joints"),
        ("Grounded cap", "App::FeaturePython", "Joints"),
        ("Grounded elbow", "App::FeaturePython", "Joints"),
        ("Grounded head", "App::FeaturePython", "Joints"),
        ("Grounded rail", "App::FeaturePython", "Joints"),
        ("Joints", "Assembly::JointGroup", "Assembly"),
        ("LMP-0001 Base plate and pivot boss", "App::Part", "Make"),
        ("LMP-0001 solid", "Part::Feature", "LMP-0001 Base plate and pivot boss"),
        ("LMP-0004 Lamp head", "App::Part", "Buy"),
        ("LMP-0004 solid", "Part::Feature", "LMP-0004 Lamp head"),
        ("Make", "App::DocumentObjectGroup", None),
        ("arm", "App::Link", "Assembly"),
        ("arm_sub Arm", "Assembly::AssemblyObject", None),
        ("base", "App::Link", "Assembly"),
        ("cap", "App::Link", "elbow_sub Elbow"),
        ("elbow", "App::Link", "arm_sub Arm"),
        ("elbow_sub Elbow", "Assembly::AssemblyObject", None),
        ("head", "App::Link", "arm_sub Arm"),
        ("rail", "App::Link", "rail_sub Rail"),
        ("rail_sub Rail", "Assembly::AssemblyObject", "arm_sub Arm"),
    ]


def test_a_subassembly_that_an_occurrence_places_is_a_hidden_definition_and_one_that_none_places_is_shown() -> (
    None
):
    tree = structure(scene(), SOLIDS).model_dump(mode="json", by_alias=True, exclude_unset=True)
    shown = {
        each["label"]: each["properties"]["Visibility"]
        for each in tree["objects"]
        if each["typeId"] == "Assembly::AssemblyObject"
    }

    assert shown == {
        "Assembly": True,
        "arm_sub Arm": False,
        "elbow_sub Elbow": False,
        "rail_sub Rail": True,
    }


def test_the_document_is_labelled_with_the_project_and_stamped_draft() -> None:
    tree = structure(scene(), SOLIDS).model_dump(mode="json", by_alias=True, exclude_unset=True)

    assert tree["label"] == "lamp-fdm"
    assert tree["meta"] == {
        "version": "0.1.0",
        "versionCommit": COMMIT,
        "status": "DRAFT",
        "createdBy": "benchhand",
        "comment": "DRAFT, NOT APPROVED",
    }


def test_a_link_names_the_app_part_of_its_part_or_the_assembly_of_its_subassembly() -> None:
    tree = structure(scene(), SOLIDS).model_dump(mode="json", by_alias=True, exclude_unset=True)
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
        "rail": "LMP-0001 Base plate and pivot boss",
    }


def test_a_link_sits_at_its_at_and_rot_as_a_row_major_matrix() -> None:
    tree = structure(scene(), SOLIDS).model_dump(mode="json", by_alias=True, exclude_unset=True)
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
    tree = structure(CadAppDocumentExportInput.model_validate(body), SOLIDS)
    base = next(
        each
        for each in tree.model_dump(mode="json", by_alias=True, exclude_unset=True)["objects"]
        if each["label"] == "base"
    )

    assert base["properties"]["Placement"][:3] == pytest.approx([math.cos(math.pi / 2), -1, 0], abs=1e-12)


def test_each_kind_has_only_its_own_properties() -> None:
    tree = structure(scene(), SOLIDS).model_dump(mode="json", by_alias=True, exclude_unset=True)
    properties = {each["label"]: each["properties"] for each in tree["objects"]}

    assert properties["LMP-0001 solid"] == {
        "Visibility": True,
        "Placement": IDENTITY,
        "ShapeType": "Solid",
        "Material": {"name": "PETG", "density_g_cm3": 1.27},
    }
    assert properties["LMP-0004 solid"] == {"Visibility": True, "Placement": IDENTITY, "ShapeType": "Solid"}
    assert properties["LMP-0001 Base plate and pivot boss"] == {"Visibility": False, "Placement": IDENTITY}
    assert properties["Assembly"] == {"Visibility": True, "Placement": IDENTITY}
    assert set(properties["base"]) == {"Visibility", "LinkedObject", "Placement"}


def matrix_product(outer: list[float], inner: list[float]) -> list[float]:
    return [
        sum(outer[4 * row + k] * inner[4 * k + col] for k in range(4)) for row in range(4) for col in range(4)
    ]


def read_instances(tree: CadAppDocumentExportOutput) -> dict[str, tuple[str, list[float]]]:
    """The instances that a document of ``tree`` shows, by instance path: from the root's Assembly, a link puts its
    target at its own placement (FreeCAD ignores the target's, as ``LinkTransform`` is false), and an Assembly in
    another keeps the path and moves by its own placement."""
    found = {each.label: each for each in tree.objects}
    held: dict[str, list[Any]] = defaultdict(list)
    for each in tree.objects:
        if each.parent is not None:
            held[each.parent].append(each)
    instances: dict[str, tuple[str, list[float]]] = {}
    stack = [("Assembly", "", IDENTITY)]
    while stack:
        holder, prefix, world = stack.pop()
        for child in held[holder]:
            properties = child.properties
            if child.type_id == "App::Link":
                target = found[properties.linked_object]
                path = f"{prefix}/{child.label}" if prefix else child.label
                moved = matrix_product(world, properties.placement)
                if target.type_id == "App::Part":
                    instances[path] = (target.label.split(" ")[0], moved)
                else:
                    stack.append((target.label, path, moved))
            elif child.type_id == "Assembly::AssemblyObject":
                stack.append((child.label, prefix, matrix_product(world, properties.placement)))
    return instances


def kernel_instances(body: CadAppDocumentExportInput) -> dict[str, tuple[str, list[float]]]:
    """The same scene through M3.3a's ``build_scene``: its instance paths, parts and world placements."""
    assembly = AssemblyFile.model_validate(
        {
            "subassembly": {
                each.id: {"title": each.title} | ({"parent": each.parent} if each.parent else {})
                for each in body.subassemblies
            },
            "occurrence": {
                each.id: {"at": each.at, "rot": each.rot.model_dump()}
                | ({"pn": each.pn} if each.pn else {"sub": each.sub})
                | ({"parent": each.parent} if each.parent else {})
                for each in body.occurrences
            },
        }
    )
    parts = {
        each.pn: PartFile.model_validate({"title": each.title, "supply": "make", "process": "fdm"})
        for each in body.parts
    }
    built = build_scene("lamp", assembly, parts)
    assert isinstance(built, Built)
    return {each.path: (each.pn, list(each.placement)) for each in built.instances}


def assert_same_instances(body: CadAppDocumentExportInput) -> None:
    shown = read_instances(structure(body, {part.pn: 1 for part in body.parts}))
    kernel = kernel_instances(body)

    assert sorted(shown) == sorted(kernel)
    for path, (pn, placement) in kernel.items():
        assert shown[path][0] == pn
        assert shown[path][1] == pytest.approx(placement, abs=1e-9)


def test_the_instances_of_the_expected_tree_are_the_kernels_for_a_subassembly_placed_twice_and_one_nested() -> (
    None
):
    assert_same_instances(scene())
    assert sorted(read_instances(structure(scene(), SOLIDS))) == [
        "arm/elbow/cap",
        "arm/head",
        "arm/rail",
        "base",
    ]


def test_a_subassembly_placed_twice_has_two_instances_and_none_at_its_definitions_origin() -> None:
    body = scene(
        subassemblies=[{"id": "arm_sub", "title": "Arm"}],
        occurrences=[
            occurrence("arm-l", sub="arm_sub", at=[100, 0, 0]),
            occurrence("arm-r", sub="arm_sub", at=[-100, 0, 0], rot={"axis": [0, 0, 1], "deg": 180}),
            occurrence("ring", pn="LMP-0001", parent="arm_sub", at=[10, 0, 0]),
        ],
    )

    assert_same_instances(body)
    assert sorted(read_instances(structure(body, SOLIDS))) == ["arm-l/ring", "arm-r/ring"]


def test_a_subassembly_defined_under_one_it_is_placed_in_is_a_chain_and_not_a_cycle() -> None:
    """``a`` is defined under ``b``, placed at the top, and ``b`` is placed inside ``a``: M3.3a resolves
    ``root → a → b``, because a subassembly that an occurrence places has no implicit place."""
    body = scene(
        subassemblies=[{"id": "a", "title": "A", "parent": "b"}, {"id": "b", "title": "B"}],
        occurrences=[
            occurrence("top-a", sub="a", at=[1, 0, 0]),
            occurrence("in-a", sub="b", parent="a", at=[0, 2, 0]),
            occurrence("pin", pn="LMP-0004", parent="b", at=[0, 0, 3]),
        ],
    )

    assert_same_instances(body)
    assert list(read_instances(structure(body, SOLIDS))) == ["top-a/in-a/pin"]


def test_an_unplaced_subassembly_in_a_placed_one_moves_with_each_instance_of_it() -> None:
    body = scene(
        subassemblies=[
            {"id": "outer", "title": "Outer"},
            {"id": "inner", "title": "Inner", "parent": "outer"},
        ],
        occurrences=[
            occurrence("o1", sub="outer", at=[10, 0, 0]),
            occurrence("o2", sub="outer", at=[20, 0, 0]),
            occurrence("pin", pn="LMP-0004", parent="inner", at=[0, 1, 0]),
        ],
    )

    assert_same_instances(body)
    assert sorted(read_instances(structure(body, SOLIDS))) == ["o1/pin", "o2/pin"]


def test_a_part_of_several_solids_has_a_solid_numbered_for_each_and_each_holds_the_material() -> None:
    tree = structure(scene(), {"LMP-0001": 3, "LMP-0004": 1}).model_dump(
        mode="json", by_alias=True, exclude_unset=True
    )
    solids = {
        each["label"]: each["properties"] for each in tree["objects"] if each["typeId"] == "Part::Feature"
    }

    assert sorted(solids) == ["LMP-0001 solid 1", "LMP-0001 solid 2", "LMP-0001 solid 3", "LMP-0004 solid"]
    assert [each.get("Material", {}).get("name") for label, each in sorted(solids.items())] == [
        "PETG",
        "PETG",
        "PETG",
        None,
    ]
    assert {each["parent"] for each in tree["objects"] if each["label"].startswith("LMP-0001 solid")} == {
        "LMP-0001 Base plate and pivot boss"
    }


SHIFTED = [1.0, 0.0, 0.0, 20.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
"""A solid's pose in its STEP 20 mm along x, as a STEP that places a solid by a transform holds it."""


def solid_placements(tree: CadAppDocumentExportOutput) -> dict[str, list[float] | None]:
    return {each.label: each.properties.placement for each in tree.objects if each.type_id == "Part::Feature"}


def test_each_solid_sits_at_its_pose_in_the_step_and_a_part_whose_poses_are_not_given_at_the_identity() -> (
    None
):
    tree = structure(scene(), {"LMP-0001": 2, "LMP-0004": 1}, {"LMP-0001": [IDENTITY, SHIFTED]})

    assert solid_placements(tree) == {
        "LMP-0001 solid 1": IDENTITY,
        "LMP-0001 solid 2": SHIFTED,
        "LMP-0004 solid": IDENTITY,
    }


@pytest.mark.parametrize(
    ("poses", "mentions"),
    [
        ({"LMP-0001": [IDENTITY]}, "2 measured solids and 1 poses"),
        ({"LMP-0001": [IDENTITY, IDENTITY, IDENTITY]}, "2 measured solids and 3 poses"),
        ({"LMP-0001": [IDENTITY, IDENTITY[:12]]}, "4×4 matrix"),
        ({"LMP-0001": [IDENTITY, [math.nan] * 16]}, "finite"),
    ],
)
def test_poses_that_dont_number_the_solids_or_arent_matrices_give_no_tree(
    poses: dict[str, list[list[float]]], mentions: str
) -> None:
    with pytest.raises(DocumentTreeError, match=mentions):
        structure(scene(), {"LMP-0001": 2, "LMP-0004": 1}, poses)


BOX = [0.0, 0.0, 0.0, 10.0, 10.0, 10.0]
RAISED = [0.0, 0.0, 5.0, 10.0, 10.0, 15.0]
"""A solid's bounding box in its STEP, and the same solid 5 mm up along z: a move baked into its geometry."""
TWO = {"LMP-0001": 2, "LMP-0004": 1}
EVERY_BOX = {"LMP-0001": [BOX, RAISED], "LMP-0004": [BOX]}


def solid_boxes(tree: CadAppDocumentExportOutput) -> dict[str, list[float] | None]:
    return {each.label: each.properties.bound_box for each in tree.objects if each.type_id == "Part::Feature"}


def test_each_solid_has_the_bounding_box_measured_of_it_in_the_step() -> None:
    tree = expected_document_tree(scene(), TWO, bounds=EVERY_BOX)

    assert solid_boxes(tree) == {"LMP-0001 solid 1": BOX, "LMP-0001 solid 2": RAISED, "LMP-0004 solid": BOX}
    assert solid_placements(tree) == dict.fromkeys(solid_placements(tree), IDENTITY)


def test_a_structure_only_tree_has_no_box_and_is_not_the_tree_of_a_box() -> None:
    plain = structure(scene(), SOLIDS)
    boxed = expected_document_tree(scene(), SOLIDS, bounds={"LMP-0001": [BOX], "LMP-0004": [BOX]})

    assert set(solid_boxes(plain).values()) == {None}
    assert plain.model_dump(mode="json") != boxed.model_dump(mode="json")


def test_a_solid_moved_by_its_geometry_with_its_placement_at_the_identity_is_not_the_expected_tree() -> None:
    """The document of a builder that bakes a 5 mm move into a solid's shape keeps its Placement at the identity, as
    the expectation has it, and reports the moved box: only the box tells the two trees apart."""
    expected = expected_document_tree(scene(), SOLIDS, bounds={"LMP-0001": [BOX], "LMP-0004": [BOX]})
    baked = expected_document_tree(scene(), SOLIDS, bounds={"LMP-0001": [RAISED], "LMP-0004": [BOX]})

    assert solid_placements(baked) == solid_placements(expected)
    assert expected.model_dump(mode="json") != baked.model_dump(mode="json")
    assert solid_boxes(baked) == {"LMP-0001 solid": RAISED, "LMP-0004 solid": BOX}


@pytest.mark.parametrize(
    ("bounds", "mentions"),
    [
        (None, "needs the box of each solid"),
        ({}, "LMP-0001 has no measured boxes"),
        ({"LMP-0001": [BOX, RAISED]}, "LMP-0004 has no measured boxes"),
        ({"LMP-0001": [BOX], "LMP-0004": [BOX]}, "2 measured solids and 1 boxes"),
        ({"LMP-0001": [BOX, BOX, BOX], "LMP-0004": [BOX]}, "2 measured solids and 3 boxes"),
        ({"LMP-0001": [BOX, BOX[:5]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, [*BOX, 0.0]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, [0.0, 0.0, 0.0, math.inf, 1.0, 1.0]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, [0.0, 0.0, 0.0, math.nan, 1.0, 1.0]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, [0.0, 0.0, 10.0, 1.0, 1.0, 0.0]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, [True, 0, 0, 1, 1, 1]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, ["0", "0", "0", "1", "1", "1"]], "LMP-0004": [BOX]}, "finite numbers"),
        ({"LMP-0001": [BOX, "000111"], "LMP-0004": [BOX]}, "finite numbers"),
    ],
)
def test_a_tree_that_checks_the_geometry_has_a_box_for_every_solid_or_gives_no_tree(
    bounds: dict[str, list[Any]] | None, mentions: str
) -> None:
    with pytest.raises(DocumentTreeError, match=mentions):
        expected_document_tree(scene(), TWO, bounds=bounds)


def test_a_structure_only_tree_takes_no_boxes() -> None:
    with pytest.raises(DocumentTreeError, match="structure-only"):
        expected_document_tree(scene(), TWO, bounds=EVERY_BOX, structure_only=True)


class Counted(list[Any]):
    """A box that counts how many of its numbers were read."""

    reads = 0

    def __iter__(self) -> Any:
        type(self).reads += 1
        return super().__iter__()


def test_the_count_of_boxes_is_checked_before_any_box_is_read() -> None:
    Counted.reads = 0
    boxes = [Counted(BOX) for _ in range(3)]

    with pytest.raises(DocumentTreeError, match="2 measured solids and 3 boxes"):
        expected_document_tree(scene(), TWO, bounds={"LMP-0001": boxes, "LMP-0004": [BOX]})

    assert Counted.reads == 0


def test_boxes_agree_within_the_tolerance_and_not_at_or_past_it() -> None:
    just_under = [value + 0.9 * BOUND_BOX_TOLERANCE_MM for value in BOX]
    just_over = [*BOX[:5], BOX[5] + 1.1 * BOUND_BOX_TOLERANCE_MM]
    at = [BOUND_BOX_TOLERANCE_MM, *BOX[1:]]

    assert bound_boxes_agree(BOX, BOX)
    assert bound_boxes_agree(BOX, just_under)
    assert not bound_boxes_agree(BOX, just_over)
    assert not bound_boxes_agree(BOX, at)
    assert not bound_boxes_agree(BOX, BOX[:5])
    assert not bound_boxes_agree(BOX, [math.nan, *BOX[1:]])


@pytest.mark.parametrize("solids", [{"LMP-0001": 1}, {"LMP-0001": 1, "LMP-0004": 0}])
def test_a_part_with_no_measured_solid_has_no_expected_tree(solids: dict[str, int]) -> None:
    with pytest.raises(DocumentTreeError, match="LMP-0004"):
        structure(scene(), solids)


def test_a_subassembly_label_of_265_characters_is_a_label_a_link_a_parent_and_a_target() -> None:
    outer, inner = "o" * 64, "i" * 64
    body = scene(
        subassemblies=[
            {"id": outer, "title": "T" * 200},
            {"id": inner, "title": "U" * 200, "parent": outer},
        ],
        occurrences=[occurrence("hold", sub=outer), occurrence("pin", pn="LMP-0004", parent=inner)],
    )

    tree = structure(body, SOLIDS)
    dumped = CadAppDocumentExportOutput.model_validate(
        tree.model_dump(mode="json", by_alias=True, exclude_unset=True)
    ).model_dump(mode="json", by_alias=True, exclude_unset=True)
    by_label = {each["label"]: each for each in dumped["objects"]}
    outer_label, inner_label = f"{outer} {'T' * 200}", f"{inner} {'U' * 200}"

    assert len(outer_label) == len(inner_label) == 265
    assert by_label[inner_label]["parent"] == outer_label
    assert by_label["pin"]["parent"] == inner_label
    assert by_label["hold"]["properties"]["LinkedObject"] == outer_label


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
        structure(scene(**change), SOLIDS)


SHIFTED_POSE = [1.0, 0.0, 0.0, 50.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def build_record(
    pn: str, solids: int, per_solid: list[dict[str, Any]] | None, **readback: bool
) -> PartBuildRecord:
    """A part's build record of ``solids`` solids, with the kernel's ``per_solid`` measures or none, and a
    read-back that is valid with the declared solids unless ``readback`` says otherwise."""
    metrics: dict[str, Any] = {
        "volume_mm3": 1000.0,
        "solids": solids,
        "faces": 6,
        "bounds_mm": {"min": [0.0, 0.0, 0.0], "max": [10.0, 10.0, 15.0]},
    }
    if per_solid is not None:
        metrics["per_solid"] = per_solid
    return PartBuildRecord.model_validate(
        {
            "pn": pn,
            "kernel": {"name": "cadquery", "version": "2.5.2"},
            "outputs": [{"path": f"parts/{pn}.glb", "sha256": "0" * 64}],
            "metrics": metrics,
            "readback": {"valid": True, "solids_match": True, "agreement": "agree"} | readback,
            "glb": {"faces": 6, "edges_node": 1},
            "warnings": [],
        }
    )


def test_the_build_records_give_each_solid_its_box_and_pose_so_the_tree_checks_the_geometry() -> None:
    """bhn-hdcaj.35: the kernel's ``per_solid`` of each record is what the tree takes, and the tree has a box on
    every solid, so it isn't ``structure_only``."""
    records = {
        "LMP-0001": build_record(
            "LMP-0001", 2, [{"bounds_mm": BOX, "pose": IDENTITY}, {"bounds_mm": RAISED, "pose": SHIFTED_POSE}]
        ),
        "LMP-0004": build_record("LMP-0004", 1, [{"bounds_mm": BOX, "pose": IDENTITY}]),
    }

    measured = measured_solids(records)
    tree = expected_document_tree(scene(), *measured)

    assert measured == MeasuredSolids(
        {"LMP-0001": 2, "LMP-0004": 1},
        {"LMP-0001": [IDENTITY, SHIFTED_POSE], "LMP-0004": [IDENTITY]},
        {"LMP-0001": [BOX, RAISED], "LMP-0004": [BOX]},
    )
    assert solid_boxes(tree) == {"LMP-0001 solid 1": BOX, "LMP-0001 solid 2": RAISED, "LMP-0004 solid": BOX}
    assert solid_placements(tree)["LMP-0001 solid 2"] == SHIFTED_POSE


@pytest.mark.parametrize(
    ("record", "reason"),
    [
        (build_record("LMP-0001", 1, None), "measures no solid"),
        (build_record("LMP-0001", 2, [{"bounds_mm": BOX, "pose": IDENTITY}]), "has 2 solids and measures 1"),
        (build_record("LMP-0004", 1, [{"bounds_mm": BOX, "pose": IDENTITY}]), "is the record of LMP-0004"),
    ],
    ids=["older-provider", "count-differs", "another-part"],
)
def test_a_record_without_a_measure_for_each_of_its_solids_gives_no_measured_solids(
    record: PartBuildRecord, reason: str
) -> None:
    """A record from a provider before protocol 2.11.0, one whose measures don't number its solids, or another
    part's, gives no boxes, so no tree stands in for one that checks the geometry."""
    with pytest.raises(DocumentTreeError, match=reason):
        measured_solids({"LMP-0001": record})


@pytest.mark.parametrize("failed", ["valid", "solids_match"])
def test_a_record_whose_readback_failed_gives_no_measured_solids(failed: str) -> None:
    """A read-back that isn't valid, or found other than the solids the build required, measured a STEP that isn't
    the part: its one box would make a tree that a one-solid document of a two-solid part matches. Cache reuse
    refuses the same record (``keys.stands_in``)."""
    record = build_record("LMP-0001", 1, [{"bounds_mm": BOX, "pose": IDENTITY}], **{failed: False})

    with pytest.raises(DocumentTreeError, match="read-back"):
        measured_solids({"LMP-0001": record})


def readback(tree: CadAppDocumentExportOutput, change: Any) -> CadAppDocumentExportOutput:
    """``tree`` as a readback reports it, its wire form changed by ``change``."""
    wire = tree.model_dump(mode="json", by_alias=True, exclude_none=True)
    for each in wire["objects"]:
        each.setdefault("parent", None)
    change(wire)
    return CadAppDocumentExportOutput.model_validate(wire)


def objects(wire: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {each["label"]: each for each in wire["objects"]}


def test_a_readback_equal_to_the_expected_tree_within_its_tolerances_has_no_difference() -> None:
    tree = expected_document_tree(scene(), TWO, bounds=EVERY_BOX)

    def nudged(wire: dict[str, Any]) -> None:
        objects(wire)["arm"]["properties"]["Placement"][3] += 9e-10
        objects(wire)["LMP-0001 solid 1"]["properties"]["BoundBox"][5] += 1.9e-7

    assert tree_differences(tree, readback(tree, lambda _wire: None)) == []
    assert tree_differences(tree, readback(tree, nudged)) == []


@pytest.mark.parametrize(
    ("change", "differing"),
    [
        (lambda wire: objects(wire)["arm"]["properties"]["Placement"].__setitem__(3, 160 + 2e-9), ["arm"]),
        (
            lambda wire: objects(wire)["LMP-0004 solid"]["properties"]["BoundBox"].__setitem__(0, 2e-7),
            ["LMP-0004 solid"],
        ),
        (lambda wire: objects(wire)["LMP-0001 solid 1"]["properties"].pop("Material"), ["LMP-0001 solid 1"]),
        (lambda wire: objects(wire)["LMP-0004 solid"]["properties"].pop("BoundBox"), ["LMP-0004 solid"]),
        (lambda wire: objects(wire)["head"].__setitem__("parent", "Assembly"), ["head"]),
        (lambda wire: wire["objects"].remove(objects(wire)["cap"]), ["cap"]),
        (lambda wire: wire["meta"].__setitem__("status", "APPROVED"), ["meta"]),
        (lambda wire: wire.__setitem__("label", "lamp"), ["label"]),
        (lambda wire: wire["objects"].append(dict(objects(wire)["cap"])), ["objects"]),
    ],
    ids=["placement", "box", "material", "no-box", "parent", "lost", "meta", "label", "twice"],
)
def test_a_readback_that_differs_names_what_differs(change: Any, differing: list[str]) -> None:
    tree = expected_document_tree(scene(), TWO, bounds=EVERY_BOX)

    assert tree_differences(tree, readback(tree, change)) == differing


def turned(radians: float, axis: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> list[float]:
    """The placement of a rotation by ``radians`` about ``axis``, at the origin (Rodrigues)."""
    length = math.hypot(*axis)
    x, y, z = (each / length for each in axis)
    cos, sin = math.cos(radians), math.sin(radians)
    more = 1 - cos
    return [
        cos + x * x * more, x * y * more - z * sin, x * z * more + y * sin, 0.0,
        y * x * more + z * sin, cos + y * y * more, y * z * more - x * sin, 0.0,
        z * x * more - y * sin, z * y * more + x * sin, cos + z * z * more, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def placed(label: str, placement: list[float]) -> Any:
    return lambda wire: objects(wire)[label]["properties"].__setitem__("Placement", placement)


@pytest.mark.parametrize(
    ("change", "differing"),
    [
        (placed("base", turned(1.4e-9)), ["base"]),
        (placed("base", turned(0.9e-9)), []),
        (
            placed(
                "base", [*IDENTITY[:3], 7e-10, *IDENTITY[4:7], 7e-10, *IDENTITY[8:11], 7e-10, *IDENTITY[12:]]
            ),
            ["base"],
        ),
        (
            placed(
                "base", [*IDENTITY[:3], 5e-10, *IDENTITY[4:7], 5e-10, *IDENTITY[8:11], 5e-10, *IDENTITY[12:]]
            ),
            [],
        ),
        (
            placed(
                "base", [1 + 5e-10, *IDENTITY[1:5], 1 + 5e-10, *IDENTITY[6:10], 1 + 5e-10, *IDENTITY[11:]]
            ),
            ["base"],
        ),
        (placed("base", [-1.0, *IDENTITY[1:5], -1.0, *IDENTITY[6:]]), ["base"]),
    ],
    ids=["1.4e-9-rad", "0.9e-9-rad", "1.2e-9-mm", "0.9e-9-mm", "scaled", "turned-half"],
)
def test_a_placement_is_compared_as_a_pose_by_its_rotation_angle_and_its_origin_distance(
    change: Any, differing: list[str]
) -> None:
    """PR #1211 review r1 (P1): M4.18 bounds a link's placement at 1e-9 rad and 1e-9 mm. A rotation of 1.4e-9 rad
    about [1, 1, 1], or an origin 1.2e-9 mm away along the diagonal, moves no matrix entry by as much as 1e-9 and is
    still past the bound; a matrix that scales is no pose."""
    tree = expected_document_tree(scene(), TWO, bounds=EVERY_BOX)
    assert max(abs(a - b) for a, b in zip(turned(1.4e-9), IDENTITY, strict=True)) < 1e-9

    assert tree_differences(tree, readback(tree, change)) == differing


class Untouched(dict[str, Any]):
    """Bounds that note every read."""

    reads: list[str]

    def __init__(self, given: dict[str, Any]) -> None:
        super().__init__(given)
        self.reads = []

    def __getitem__(self, key: str) -> Any:
        self.reads.append(key)
        return super().__getitem__(key)


def test_a_tree_past_the_read_back_bound_is_refused_before_any_object_is_made() -> None:
    """PR #1211 review r1 (P2): the count of objects is checked before the tree is made, so 120,000 solids, past the
    100,000 objects a read-back tree holds, read no box of a part."""
    bounds = Untouched({"LMP-0001": [BOX] * 60_000, "LMP-0004": [BOX] * 60_000})

    with pytest.raises(DocumentTreeError, match="past the 100000"):
        expected_document_tree(scene(), {"LMP-0001": 60_000, "LMP-0004": 60_000}, bounds=bounds)
    assert bounds.reads == []
