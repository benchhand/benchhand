# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product and scene tree message of the assemble stage (spec 016 FR-021, FR-058's host half; research R14;
SC-004's host half): the trees of a synthetic assembly with one context part, one tool and one kit item equal
spec 006's expected groups, a single part gives one product and one scene tree, and the message validates against
``ExportTree``."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import ExportTree
from benchhand_core.kernel.trees import KERNEL_TREE_REFUSED, TreeRefusedError, assembly_tree, part_tree
from benchhand_core.record.model import Assembly, Part
from pydantic import ValidationError

MADE, BOUGHT, EXISTING, TOOL, KIT = "LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004", "LMP-0005"
DIMENSIONS = {
    "status": "known",
    "value": {"lower": 18, "upper": 40, "units": "mm"},
    "basis": "user_declared",
    "sources": [{"kind": "user", "reference": "Desk thickness", "origin": "product owner"}],
}
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def part(pn: str, make_buy: str, **fields: object) -> Part:
    document: dict[str, Any] = {
        "PN": pn,
        "rev": "A",
        "title": "Synthetic part",
        "material": "PETG",
        "process": "other",
        "finish": "As printed",
        "mass_target": None,
        "make_buy": make_buy,
    }
    if make_buy == "existing":
        document["existing"] = {"dimensions": DIMENSIONS}
    return Part.model_validate(document | fields)


PARTS = {
    MADE: part(MADE, "make"),
    BOUGHT: part(BOUGHT, "buy", purchased_class="fasteners"),
    EXISTING: part(EXISTING, "existing"),
    TOOL: part(TOOL, "make"),
    KIT: part(KIT, "make"),
    "LMP-0006": part("LMP-0006", "existing"),
    "LMP-0007": part("LMP-0007", "existing"),
    "LMP-0008": part("LMP-0008", "make"),
}


def assembly(occurrences: list[dict[str, Any]], subassemblies: list[dict[str, Any]]) -> Assembly:
    return Assembly.model_validate({"joints": [], "occurrences": occurrences, "subassemblies": subassemblies})


def moved(x: float) -> list[float]:
    return [1.0, 0.0, 0.0, x, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def node(key: str, label: str, children: list[dict[str, Any]], hidden: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "hidden": hidden, "children": children}


def leaf(occurrence: str, pn: str, placement: list[float] = IDENTITY) -> dict[str, Any]:
    return {"occurrence": occurrence, "pn": pn, "placement": placement}


def lamp() -> Assembly:
    """One made part moved 10 mm, one bought fastener, the customer's desk, a tool and a kit item, all in `base`."""
    return assembly(
        [
            {"id": "arm", "PN": MADE, "placement": {"translation_mm": [10, 0, 0]}},
            {"id": "screw", "PN": BOUGHT},
            {"id": "desk", "PN": EXISTING},
            {"id": "jig", "PN": TOOL, "role": "tooling"},
            {"id": "spare", "PN": KIT, "role": "kit"},
        ],
        [{"id": "base", "title": "Base", "occurrences": ["@arm", "@screw", "@desk", "@jig", "@spare"]}],
    )


PARTS_FOR_LAMP = {**PARTS, MADE: part(MADE, "make", model_frame="part_local")}

PRODUCT_BASE = node(
    "base",
    "Base",
    [
        node("group-made", "[Made]", [leaf("arm", MADE, moved(10.0))]),
        node(
            "group-purchased",
            "[Purchased]",
            [node("group-fasteners", "[Fasteners]", [leaf("screw", BOUGHT)])],
        ),
    ],
)
KIT_GROUP = node(
    "group-kit",
    "[Kit]",
    [node("group-made", "[Made]", [leaf("spare", KIT)]), node("group-purchased", "[Purchased]", [])],
    hidden=True,
)


def test_the_product_tree_holds_the_built_subassembly_and_the_kit_and_no_context_or_tool() -> None:
    tree = assembly_tree("lamp", lamp(), PARTS_FOR_LAMP)

    assert tree.model_dump(mode="json", exclude_none=True)["product"] == node(
        "product", "lamp", [PRODUCT_BASE, KIT_GROUP]
    )


def test_the_scene_tree_holds_the_product_then_context_then_tooling() -> None:
    tree = assembly_tree("lamp", lamp(), PARTS_FOR_LAMP)

    assert tree.model_dump(mode="json", exclude_none=True)["scene"] == node(
        "scene",
        "lamp",
        [
            node("group-product", "[Product]", [PRODUCT_BASE, KIT_GROUP]),
            node(
                "group-context", "[Context]", [node("group-existing", "[Existing]", [leaf("desk", EXISTING)])]
            ),
            node("group-tooling", "[Tooling]", [leaf("jig", TOOL)], hidden=True),
        ],
    )


def test_a_pair_of_occurrences_is_in_the_scene_and_only_the_shipping_ones_in_the_product() -> None:
    tree = assembly_tree("lamp", lamp(), PARTS_FOR_LAMP).model_dump(mode="json", exclude_none=True)

    def occurrences(root: dict[str, Any]) -> list[str]:
        found: list[str] = []
        for child in root["children"]:
            found += occurrences(child) if "children" in child else [child["occurrence"]]
        return found

    assert occurrences(tree["product"]) == ["arm", "screw", "spare"]
    assert occurrences(tree["scene"]) == ["arm", "screw", "spare", "desk", "jig"]


def test_the_message_validates_against_export_tree() -> None:
    tree = assembly_tree("lamp", lamp(), PARTS_FOR_LAMP)

    assert ExportTree.model_validate(tree.model_dump(mode="json", exclude_none=True)) == tree
    assert tree.model == "lamp"


def test_a_subassembly_title_of_200_characters_is_a_label_and_one_of_201_is_refused_before_dispatch() -> None:
    """The record takes any title of 1 or more characters, and a subassembly's is its node's label, which the
    export tree holds to 200."""
    titled = {"id": "base", "title": "T" * 200, "occurrences": ["@arm"]}
    record = assembly([{"id": "arm", "PN": MADE}], [titled])

    tree = assembly_tree("lamp", record, PARTS)

    product = tree.model_dump(mode="json", exclude_none=True)["product"]
    assert product["children"][0]["label"] == "T" * 200
    with pytest.raises(TreeRefusedError, match=r"breaks its contract"):
        assembly_tree("lamp", assembly([{"id": "arm", "PN": MADE}], [titled | {"title": "T" * 201}]), PARTS)


def test_a_jointed_assembly_s_scene_holds_no_joint_pose_envelope_finding_or_construction_group() -> None:
    # FR-021: the request carries occurrences and their groups only, so a record with a joint gives the same
    # scene as one without, and no empty [Joints], [Poses], [Envelopes], [Findings] or [Construction] node.
    record = lamp().model_dump(mode="json", by_alias=True, exclude_none=True)
    record["joints"] = [
        {
            "id": "J-001",
            "type": "revolute",
            "parent": "@desk",
            "child": "@arm",
            "axis": [0, 0, 1],
            "origin": [0, 0, 0],
            "min": -90,
            "max": 90,
            "nominal": 0,
        }
    ]

    scene = assembly_tree("lamp", Assembly.model_validate(record), PARTS_FOR_LAMP).model_dump(
        mode="json", exclude_none=True
    )["scene"]

    assert [(child["key"], child["label"]) for child in scene["children"]] == [
        ("group-product", "[Product]"),
        ("group-context", "[Context]"),
        ("group-tooling", "[Tooling]"),
    ]
    assert (
        scene
        == assembly_tree("lamp", lamp(), PARTS_FOR_LAMP).model_dump(mode="json", exclude_none=True)["scene"]
    )


@pytest.mark.parametrize(
    ("place", "member"),
    [("tree", "views"), ("scene", "markers"), ("scene", "findings")],
)
def test_the_message_has_no_member_for_a_saved_view_a_joint_marker_or_a_finding(
    place: str, member: str
) -> None:
    # FR-021: the host builds the request through ExportTree, which refuses content the request can't carry.
    tree = assembly_tree("lamp", lamp(), PARTS_FOR_LAMP).model_dump(mode="json", exclude_none=True)
    holder = tree if place == "tree" else tree["scene"]
    holder[member] = [{"name": "Section A", "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1]}}]

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ExportTree.model_validate(tree)


def test_context_groups_follow_fr_041_s_order_and_reference_and_neighbours_are_hidden() -> None:
    record = assembly(
        [
            {"id": "wall", "PN": EXISTING, "context_group": "reference"},
            {"id": "shelf", "PN": "LMP-0006", "context_group": "neighbours"},
            {"id": "bracket", "PN": "LMP-0008", "role": "context", "context_group": "mounting"},
            {"id": "desk", "PN": "LMP-0007"},
            {"id": "arm", "PN": MADE},
        ],
        [{"id": "base", "title": "Base", "occurrences": ["@wall", "@shelf", "@bracket", "@desk", "@arm"]}],
    )

    scene = assembly_tree("lamp", record, PARTS).model_dump(mode="json", exclude_none=True)["scene"]

    context = scene["children"][1]
    assert [(child["key"], child["hidden"]) for child in context["children"]] == [
        ("group-mounting", False),
        ("group-existing", False),
        ("group-neighbours", True),
        ("group-reference", True),
    ]
    assert (context["key"], context["hidden"]) == ("group-context", False)
    assert [child["occurrence"] for group in context["children"] for child in group["children"]] == [
        "bracket",
        "desk",
        "shelf",
        "wall",
    ]


def test_nested_subassemblies_nest_as_the_record_nests_them_and_their_placements_compose() -> None:
    record = assembly(
        [{"id": "arm", "PN": MADE, "placement": {"translation_mm": [1, 0, 0]}}, {"id": "cap", "PN": KIT}],
        [
            {"id": "lamp", "title": "Lamp", "parts": [BOUGHT], "placement": {"translation_mm": [100, 0, 0]}},
            {
                "id": "head",
                "title": "Head",
                "occurrences": ["@arm"],
                "parent": "lamp",
                "placement": {"translation_mm": [20, 0, 0]},
            },
            {"id": "box", "title": "Box", "occurrences": ["@cap"], "parent": "lamp"},
        ],
    )
    parts = {
        **PARTS,
        **{pn: part(pn, "make", model_frame="part_local") for pn in (MADE, KIT)},
        BOUGHT: part(BOUGHT, "buy", purchased_class="fasteners", model_frame="part_local"),
    }

    product = assembly_tree("lamp", record, parts).model_dump(mode="json", exclude_none=True)["product"]

    [lamp_node] = product["children"]
    assert (lamp_node["key"], [child["key"] for child in lamp_node["children"]]) == (
        "lamp",
        ["group-made", "group-purchased", "head", "box"],
    )
    head = lamp_node["children"][2]
    assert head["children"][0]["children"] == [leaf("arm", MADE, moved(121.0))]
    bought = lamp_node["children"][1]["children"][0]["children"][0]
    assert bought == leaf("lmp-0002", BOUGHT, moved(100.0))
    assert lamp_node["children"][3]["children"][0]["children"] == [leaf("cap", KIT, moved(100.0))]


def test_a_rotated_placement_is_a_row_major_matrix() -> None:
    record = assembly(
        [
            {
                "id": "arm",
                "PN": MADE,
                "placement": {"translation_mm": [10, 0, 0], "rotation": {"axis": [0, 0, 1], "angle_deg": 90}},
            }
        ],
        [{"id": "base", "title": "Base", "occurrences": ["@arm"]}],
    )

    tree = assembly_tree("lamp", record, PARTS_FOR_LAMP).model_dump(mode="json", exclude_none=True)

    placement = tree["product"]["children"][0]["children"][0]["children"][0]["placement"]
    assert placement == pytest.approx([0, -1, 0, 10, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1], abs=1e-12)


def test_an_implicit_occurrence_carries_its_part_number_in_lower_case() -> None:
    record = Assembly.model_validate(
        {"joints": [], "subassemblies": [{"id": "base", "title": "Base", "parts": [MADE]}]}
    )

    product = assembly_tree("lamp", record, PARTS).model_dump(mode="json", exclude_none=True)["product"]

    assert product["children"][0]["children"][0]["children"] == [leaf("lmp-0001", MADE)]


# --------------------------------------------------------------------------- a single part


def test_a_made_part_gives_one_product_and_one_scene_tree() -> None:
    tree = part_tree(PARTS[MADE])

    assert tree.model_dump(mode="json", exclude_none=True) == {
        "model": MADE,
        "product": node("product", MADE, [node("group-made", "[Made]", [leaf("lmp-0001", MADE)])]),
        "scene": node(
            "scene",
            MADE,
            [
                node(
                    "group-product",
                    "[Product]",
                    [node("group-made", "[Made]", [leaf("lmp-0001", MADE)])],
                )
            ],
        ),
    }


def test_a_bought_part_sits_under_its_purchased_class() -> None:
    product = part_tree(PARTS[BOUGHT]).model_dump(mode="json", exclude_none=True)["product"]

    assert product == node(
        "product",
        BOUGHT,
        [
            node(
                "group-purchased",
                "[Purchased]",
                [node("group-fasteners", "[Fasteners]", [leaf("lmp-0002", BOUGHT)])],
            )
        ],
    )


def test_an_existing_part_has_no_model_to_export() -> None:
    with pytest.raises(TreeRefusedError, match="existing part") as raised:
        part_tree(PARTS[EXISTING])

    assert raised.value.code == KERNEL_TREE_REFUSED


# --------------------------------------------------------------------------- refusals, nothing guessed


def test_an_occurrence_with_no_part_record_is_refused() -> None:
    with pytest.raises(TreeRefusedError, match="no readable part record"):
        assembly_tree("lamp", lamp(), {k: v for k, v in PARTS_FOR_LAMP.items() if k != BOUGHT})


def test_a_record_problem_that_leaves_an_occurrence_unplaced_is_refused() -> None:
    # The arm is moved but its part is modelled in assembly coordinates (assembly.model_frame).
    with pytest.raises(TreeRefusedError, match="unplaced"):
        assembly_tree("lamp", lamp(), PARTS)


def test_a_subassembly_title_the_contract_refuses_is_refused_with_its_place() -> None:
    record = assembly(
        [{"id": "arm", "PN": BOUGHT}], [{"id": "base", "title": "T" * 201, "occurrences": ["@arm"]}]
    )

    with pytest.raises(
        TreeRefusedError, match=r"product\.children\.0\.label: String should have at most 200"
    ):
        assembly_tree("lamp", record, PARTS)


def test_a_subassembly_whose_key_would_equal_a_group_s_is_refused() -> None:
    record = assembly(
        [{"id": "arm", "PN": MADE}, {"id": "cap", "PN": BOUGHT}],
        [
            {"id": "base", "title": "Base", "occurrences": ["@arm"]},
            {"id": "group-made", "title": "Odd", "occurrences": ["@cap"], "parent": "base"},
        ],
    )

    with pytest.raises(TreeRefusedError, match="share the key group-made"):
        assembly_tree("lamp", record, PARTS)


def test_an_explicit_id_equal_to_an_implicit_occurrence_s_lower_case_part_number_is_refused() -> None:
    record = assembly(
        [{"id": "lmp-0002", "PN": MADE}],
        [{"id": "base", "title": "Base", "occurrences": ["@lmp-0002"], "parts": [BOUGHT]}],
    )

    with pytest.raises(TreeRefusedError, match="two leaves name the occurrence lmp-0002"):
        assembly_tree("lamp", record, PARTS)


def test_a_single_explicit_occurrence_whose_id_is_its_part_number_in_lower_case_is_refused() -> None:
    """The leaf of an explicit ``lmp-0001`` occurrence of ``LMP-0001`` would read as the implicit occurrence, so its
    ``@lmp-0001`` identity would be lost. It is refused, even as the tree's only leaf."""
    record = assembly(
        [{"id": "lmp-0001", "PN": MADE}], [{"id": "base", "title": "Base", "occurrences": ["@lmp-0001"]}]
    )

    with pytest.raises(TreeRefusedError, match="reads as the implicit occurrence of LMP-0001") as raised:
        assembly_tree("lamp", record, PARTS)

    assert raised.value.code == KERNEL_TREE_REFUSED


def test_an_occurrence_id_the_contract_refuses_is_refused() -> None:
    record = assembly(
        [{"id": "a" * 65, "PN": BOUGHT}], [{"id": "base", "title": "Base", "occurrences": ["@" + "a" * 65]}]
    )

    with pytest.raises(TreeRefusedError, match=r"leaf aaaa.*occurrence: String should match pattern"):
        assembly_tree("lamp", record, PARTS)
