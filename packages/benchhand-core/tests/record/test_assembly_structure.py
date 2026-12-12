# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inventory's subassembly structure (spec 006 FR-010 to FR-013): nesting and its cycle check, each
member's composed placement, and the final-assembly marker that changes nothing else."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record import assembly_schema
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Assembly
from benchhand_core.record.rules import nesting
from benchhand_core.record.rules.assembly import (
    SUBASSEMBLY_DUPLICATE,
    AssemblyTooLargeError,
    Inventory,
    inventory,
)
from benchhand_core.record.rules.nesting import CYCLE, FINAL_ASSEMBLY_REPEATED, PARENT_UNKNOWN, Nesting
from benchhand_core.record.rules.pose import net_pose
from benchhand_core.record.validate import validate

PN = "LMP-0001"


def subassembly(ident: str, parent: str | None = None, **extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": ident, "title": ident, "parts": [PN], **extra}
    if parent is not None:
        entry["parent"] = parent
    return entry


def placed(record: dict[str, Any]) -> tuple[Assembly, Inventory]:
    assembly = Assembly.model_validate({"joints": [], **record})
    built, _ = inventory(assembly, {})
    return assembly, built


def codes(record: dict[str, Any]) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.pointer) for finding in nesting.check(*placed(record))]


def test_a_parent_that_names_no_subassembly_is_refused() -> None:
    record = {"subassemblies": [subassembly("base"), subassembly("arm", parent="missing")]}
    assert codes(record) == [(PARENT_UNKNOWN, "/subassemblies/1/parent")]


def test_a_subassembly_that_is_its_own_parent_is_a_cycle() -> None:
    record = {"subassemblies": [subassembly("base"), subassembly("arm", parent="arm")]}
    assert codes(record) == [(CYCLE, "/subassemblies/1/parent")]


def test_a_two_node_cycle_is_one_finding_and_its_tail_none() -> None:
    """A subassembly nested under a cycle is below it, not on it, and gets no finding of its own."""
    record = {
        "subassemblies": [
            subassembly("arm", parent="head"),
            subassembly("head", parent="arm"),
            subassembly("shade", parent="head"),
        ]
    }
    assert codes(record) == [(CYCLE, "/subassemblies/0/parent")]


def test_two_separate_cycles_are_two_findings() -> None:
    record = {
        "subassemblies": [
            subassembly("a", parent="b"),
            subassembly("b", parent="a"),
            subassembly("c", parent="c"),
        ]
    }
    assert codes(record) == [(CYCLE, "/subassemblies/0/parent"), (CYCLE, "/subassemblies/2/parent")]


def test_a_well_nested_tree_with_one_final_marker_is_clean() -> None:
    record = {"subassemblies": [subassembly("base", final_assembly=True), subassembly("arm", parent="base")]}
    assert codes(record) == []


def test_a_second_final_assembly_marker_is_refused() -> None:
    record = {
        "subassemblies": [
            subassembly("base", final_assembly=True),
            subassembly("arm", final_assembly=True),
        ]
    }
    assert codes(record) == [(FINAL_ASSEMBLY_REPEATED, "/subassemblies/1/final_assembly")]
    assert nesting.nesting(*placed(record)).final_assembly == "base"


def turn(axis: list[float], angle: float) -> dict[str, Any]:
    return {"axis": axis, "angle_deg": angle}


THREE_DEEP: dict[str, Any] = {
    "occurrences": [
        {"id": "lamp", "PN": "LMP-0002", "placement": {"translation_mm": [0, 0, 5]}},
        {"id": "socket", "PN": "LMP-0003"},
    ],
    "subassemblies": [
        # Listed innermost first, so the composition can't follow record order by accident.
        {
            "id": "head",
            "title": "Head",
            "parent": "arm",
            "occurrences": ["@lamp", "@socket"],
            "placement": {"translation_mm": [0, 0, 100]},
        },
        subassembly("arm", parent="base", placement={"rotation": turn([0, 0, 1], 90)}),
        subassembly("base", placement={"translation_mm": [10, 0, 0]}),
    ],
}


def chain(found: Nesting, ident: str) -> list[dict[str, Any]]:
    return [step.model_dump(exclude_none=True) for step in found.placement[ident]]


def test_a_three_deep_member_composes_the_placements_outermost_first() -> None:
    found = nesting.nesting(*placed(THREE_DEEP))
    base = {"translation_mm": [10.0, 0.0, 0.0]}
    arm = {"rotation": {"axis": [0.0, 0.0, 1.0], "angle_deg": 90.0}}
    head = {"translation_mm": [0.0, 0.0, 100.0]}
    assert chain(found, "lamp") == [base, arm, head, {"translation_mm": [0.0, 0.0, 5.0]}]
    # An occurrence with no placement of its own takes its subassemblies' chain unchanged.
    assert chain(found, "socket") == [base, arm, head]
    # A PN in a parts list is its own occurrence, placed by its subassembly's chain alone.
    assert chain(found, PN) == [base, arm]
    assert found.parent == {"head": "arm", "arm": "base"}


def test_a_member_of_a_cycle_has_no_composed_placement() -> None:
    record = {"subassemblies": [subassembly("root"), subassembly("arm", parent="arm")]}
    record["subassemblies"][1]["parts"] = ["LMP-0002"]
    found = nesting.nesting(*placed(record))
    assert found.placement == {PN: ()}


def test_the_nesting_order_puts_each_parent_first_and_leaves_out_a_cycle() -> None:
    """The order the resolver settles inherited roles in, carried from the inventory's one walk."""
    record = {
        "subassemblies": [
            subassembly("head", parent="arm"),
            subassembly("arm", parent="base"),
            subassembly("base"),
            subassembly("loop", parent="loop"),
        ]
    }
    assert nesting.nesting(*placed(record)).order == ("base", "arm", "head")


def test_a_final_marker_on_a_nested_subassembly_with_a_child_changes_nothing_else() -> None:
    """The marked node keeps its parent and its child, its members and every composed placement (FR-013, C3)."""
    unmarked = placed(THREE_DEEP)
    marked_record = {**THREE_DEEP, "subassemblies": [dict(item) for item in THREE_DEEP["subassemblies"]]}
    marked_record["subassemblies"][1]["final_assembly"] = True  # arm: nested in base, with head below it
    marked = placed(marked_record)
    before, after = nesting.nesting(*unmarked), nesting.nesting(*marked)
    assert (before.final_assembly, after.final_assembly) == (None, "arm")
    assert after.parent == before.parent
    assert after.placement == before.placement
    assert marked[1].subassembly_of == unmarked[1].subassembly_of
    assert dict(after.placement) and dict(marked[1].subassembly_of)


def test_a_subassembly_holds_its_own_members_not_its_childrens() -> None:
    _, built = placed(THREE_DEEP)
    assert built.subassembly_of == {"lamp": "head", "socket": "head", PN: "arm"}


def test_context_tooling_and_kit_occurrences_are_in_the_inventory() -> None:
    record = {
        "occurrences": [
            {"id": "desk", "PN": "LMP-0002", "role": "context"},
            {"id": "jig", "PN": "LMP-0003", "role": "tooling"},
            {"id": "key", "PN": "LMP-0004", "role": "kit"},
        ],
        "subassemblies": [
            {"id": "base", "title": "Base", "parts": [PN], "occurrences": ["@desk", "@jig"]},
            {"id": "spares", "title": "Spares", "parent": "base", "occurrences": ["@key"], "role": "kit"},
        ],
    }
    assembly, built = placed(record)
    assert set(built.occurrences) == {PN, "desk", "jig", "key"}
    assert set(nesting.nesting(assembly, built).placement) == {PN, "desk", "jig", "key"}


def test_a_record_past_the_size_budget_gets_no_nesting_and_no_nesting_finding() -> None:
    deep = [subassembly(f"s{index}", parent=f"s{index - 1}" if index else None) for index in range(40)]
    deep[0]["parent"] = "s0"
    assembly, built = placed({"subassemblies": deep})
    assert built.too_large
    assert nesting.check(assembly, built) == []
    with pytest.raises(AssemblyTooLargeError):
        nesting.nesting(assembly, built)


def test_validate_reports_each_nesting_finding(lamp_arm: Path) -> None:
    path = lamp_arm / "design" / "assembly.yaml"
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    record["subassemblies"][0]["parent"] = record["subassemblies"][0]["id"]
    record["subassemblies"][0]["final_assembly"] = True
    record["subassemblies"].append({**subassembly("extra", parent="nowhere"), "final_assembly": True})
    path.write_text(yaml.safe_dump(record, sort_keys=False), encoding="utf-8")
    found = {finding.code for finding in validate(lamp_arm)}
    assert {PARENT_UNKNOWN, CYCLE, FINAL_ASSEMBLY_REPEATED} <= found


def test_the_nesting_order_walks_roots_and_siblings_in_record_order_each_after_its_parent() -> None:
    record = {
        "subassemblies": [
            subassembly("stand"),
            subassembly("wiring", parent="stand"),
            subassembly("base"),
            subassembly("head", parent="stand"),
            subassembly("clamp", parent="head"),
            subassembly("arm", parent="stand"),
        ]
    }
    assembly, built = placed(record)
    expected = ("stand", "wiring", "head", "clamp", "arm", "base")
    assert built.subassembly_order == nesting.nesting(assembly, built).order == expected


# --------------------------------------------------------------------------- repeated subassembly ids


def test_a_repeated_id_is_read_from_its_first_definition_for_placement_and_cycles() -> None:
    """`a` is a root; a second `a` names `b` as its parent. The first definition holds, so there's no cycle and
    every member is placed, the second definition's too (the inventory refuses the repeat, bhn-6u25)."""
    record = {
        "subassemblies": [
            {"id": "a", "title": "a", "parts": ["LMP-0001"]},
            {"id": "b", "title": "b", "parts": ["LMP-0002"], "parent": "a"},
            {"id": "a", "title": "a", "parts": ["LMP-0003"], "parent": "b"},
        ]
    }
    assert codes(record) == []
    assert set(nesting.nesting(*placed(record)).placement) == {"LMP-0001", "LMP-0002", "LMP-0003"}


def test_a_repeated_id_never_hides_a_second_cycle() -> None:
    """`a` and `b` each nest in themselves; a second `b` names `a`. Each loop gets its own finding, at a parent
    field the record has."""
    record = {
        "subassemblies": [
            subassembly("a", parent="a"),
            subassembly("b", parent="b"),
            subassembly("b", parent="a"),
        ]
    }
    assert codes(record) == [(CYCLE, "/subassemblies/0/parent"), (CYCLE, "/subassemblies/1/parent")]


def duplicates(record: dict[str, Any]) -> tuple[list[Finding], Inventory]:
    assembly = Assembly.model_validate({"joints": [], **record})
    built, findings = inventory(assembly, {})
    return [finding for finding in findings if finding.code == SUBASSEMBLY_DUPLICATE], built


def test_a_repeated_subassembly_id_is_one_error_at_the_repeat_and_refuses_the_inventory() -> None:
    found, built = duplicates({"subassemblies": [subassembly("a"), subassembly("a")]})
    assert [(f.pointer, f.severity) for f in found] == [("/subassemblies/1/id", Severity.error)]
    assert built.refused


def test_three_definitions_of_one_id_give_a_finding_at_the_second_and_third() -> None:
    found, built = duplicates({"subassemblies": [subassembly("a"), subassembly("a"), subassembly("a")]})
    assert [f.pointer for f in found] == ["/subassemblies/1/id", "/subassemblies/2/id"]
    assert built.refused


def test_distinct_subassembly_ids_pass() -> None:
    found, built = duplicates({"subassemblies": [subassembly("a"), subassembly("b")]})
    assert found == []
    assert not built.refused


def test_the_duplicate_message_quotes_no_id() -> None:
    found, _ = duplicates({"subassemblies": [subassembly("zq-secret-id"), subassembly("zq-secret-id")]})
    assert len(found) == 1
    assert "zq-secret-id" not in found[0].message
    assert found[0].subject is None


def test_a_repeat_with_an_unknown_parent_gets_only_the_duplicate_finding_from_nesting() -> None:
    record = {"subassemblies": [subassembly("a"), subassembly("a", parent="missing")]}
    assert codes(record) == []


def test_validate_reports_a_repeated_subassembly_id(lamp_arm: Path) -> None:
    path = lamp_arm / documents.ASSEMBLY.path
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    record["subassemblies"].append(dict(record["subassemblies"][0]))
    path.write_text(yaml.safe_dump(record, sort_keys=False), encoding="utf-8")
    found = [f for f in validate(lamp_arm) if f.code == SUBASSEMBLY_DUPLICATE]
    assert [f.pointer for f in found] == [f"/subassemblies/{len(record['subassemblies']) - 1}/id"]


# --------------------------------------------------------------------------- net pose


def placement(
    translation: list[float] | None = None, axis: list[float] | None = None, angle: float = 0
) -> assembly_schema.Placement:
    raw: dict[str, Any] = {}
    if translation is not None:
        raw["translation_mm"] = translation
    if axis is not None:
        raw["rotation"] = turn(axis, angle)
    return assembly_schema.Placement.model_validate(raw)


def test_translations_with_no_rotation_add_as_the_decimals_the_record_wrote() -> None:
    pose = net_pose([placement([0.1, 0, 0]), placement([0.2, 0, 0]), placement([-0.3, 0, 0])])
    assert pose is not None and pose.rotation is None and pose.identity
    pose = net_pose([placement([1e-12, 0, 0])])
    assert pose is not None and not pose.identity


def test_an_outer_rotation_turns_the_inner_translation() -> None:
    """x -> R_outer (x + t_inner): outermost first puts the inner [10, 0, 0] on +Y after a quarter turn about Z."""
    pose = net_pose([placement(axis=[0, 0, 1], angle=90), placement([10, 0, 0])])
    assert pose is not None
    assert pose.translation == pytest.approx((0.0, 10.0, 0.0))
    reversed_pose = net_pose([placement([10, 0, 0]), placement(axis=[0, 0, 1], angle=90)])
    assert reversed_pose is not None
    assert reversed_pose.translation == pytest.approx((10.0, 0.0, 0.0))


def test_opposite_rotations_compose_to_the_identity_within_the_tolerance() -> None:
    pose = net_pose([placement(axis=[0, 0, 2], angle=90), placement(axis=[0, 0, 1], angle=-90)])
    assert pose is not None and pose.rotation is not None and pose.identity
    half = net_pose([placement(axis=[0, 0, 1], angle=90), placement(axis=[0, 0, 1], angle=90)])
    assert half is not None and not half.identity


def test_a_chain_that_leaves_the_float_range_has_no_pose() -> None:
    """Two finite 1e308 translations add exactly past the float range; the turn after them makes the next sum a
    float, which can't hold it."""
    chain = [placement([1e308, 0, 0]), placement([1e308, 0, 0]), placement(axis=[0, 0, 1], angle=90)]
    assert net_pose([*chain, placement([0, 0, 0])]) is None


def test_a_huge_angle_turns_by_its_remainder() -> None:
    """2**60 degrees is 136 degrees past a whole number of turns, so -136 degrees cancels it."""
    assert 2**60 % 360 == 136
    pose = net_pose([placement(axis=[0, 0, 1], angle=2.0**60), placement(axis=[0, 0, 1], angle=-136)])
    assert pose is not None and pose.identity


def test_a_rotation_about_no_axis_has_no_pose_but_a_whole_turn_needs_none() -> None:
    assert net_pose([placement([0, 0, 0]), placement(axis=[0, 0, 0], angle=90)]) is None
    whole = net_pose([placement(axis=[0, 0, 0], angle=360)])
    assert whole is not None and whole.identity


# --------------------------------------------------------------------------- the assembly_zero frame check


def frame_findings(root: Path, carrier: dict[str, Any], base: dict[str, Any]) -> dict[str, str]:
    """Each `assembly.model_frame` finding's subject and message, once the lamp arm's base_sub (whose parts are
    modelled assembly_zero) nests in a new `carrier` that holds one part_local ring and takes `carrier`'s
    placement, and base_sub takes `base`."""
    path = root / "design" / "assembly.yaml"
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    base_sub, arm_sub = record["subassemblies"]
    arm_sub["occurrences"].remove("@ring-base")
    base_sub.update(parent="carrier", **base)
    record["subassemblies"].append(
        {"id": "carrier", "title": "Carrier", "occurrences": ["@ring-base"], **carrier}
    )
    path.write_text(yaml.safe_dump(record, sort_keys=False), encoding="utf-8")
    return {
        str(finding.subject): finding.message
        for finding in validate(root)
        if finding.code == "assembly.model_frame"
    }


def test_an_inherited_translation_moves_an_assembly_zero_part(lamp_arm: Path) -> None:
    found = frame_findings(lamp_arm, {"placement": {"translation_mm": [10, 0, 0]}}, {})
    assert set(found) == {"LMP-0001", "LMP-0008"}
    assert "LMP-0001 has a non-identity composed placement" in found["LMP-0001"]


def test_a_cancelling_pair_of_translations_leaves_it_in_place(lamp_arm: Path) -> None:
    carrier = {"placement": {"translation_mm": [10, 0, 0]}}
    assert frame_findings(lamp_arm, carrier, {"placement": {"translation_mm": [-10, 0, 0]}}) == {}


@pytest.mark.parametrize(
    ("inner", "moved"),
    [
        # The carrier's quarter turn takes base_sub's [10, 0, 0] to [0, 10, 0], which the carrier's own
        # [0, -10, 0] cancels; base_sub's opposite turn cancels the rotation.
        ({"translation_mm": [10, 0, 0], "rotation": {"axis": [0, 0, 1], "angle_deg": -90}}, False),
        # Without the carrier's turn applied to it, [10, 0, 0] would cancel nothing.
        ({"translation_mm": [0, 10, 0], "rotation": {"axis": [0, 0, 1], "angle_deg": -90}}, True),
        ({"translation_mm": [10, 0, 0]}, True),
    ],
)
def test_a_nested_rotation_turns_what_it_holds(lamp_arm: Path, inner: dict[str, Any], moved: bool) -> None:
    carrier = {"placement": {"translation_mm": [0, -10, 0], "rotation": {"axis": [0, 0, 1], "angle_deg": 90}}}
    found = frame_findings(lamp_arm, carrier, {"placement": inner})
    assert set(found) == ({"LMP-0001", "LMP-0008"} if moved else set())


def test_a_placement_with_no_rotation_axis_fails_the_check_closed(lamp_arm: Path) -> None:
    carrier = {"placement": {"rotation": {"axis": [0, 0, 0], "angle_deg": 90}}}
    found = frame_findings(lamp_arm, carrier, {})
    assert set(found) == {"LMP-0001", "LMP-0008"}
    assert found["LMP-0008"].startswith("LMP-0008's composed placement can't be worked out")


def test_an_assembly_zero_part_in_a_self_loop_gets_only_the_cycle_finding(lamp_arm: Path) -> None:
    """base_sub nests in itself, so its assembly_zero parts have no composed placement; the cycle is the one
    fault, reported once (FR-026), and the inventory is still refused."""
    path = lamp_arm / "design" / "assembly.yaml"
    record = yaml.safe_load(path.read_text(encoding="utf-8"))
    record["subassemblies"][0]["parent"] = record["subassemblies"][0]["id"]
    path.write_text(yaml.safe_dump(record, sort_keys=False), encoding="utf-8")
    errors = [
        (finding.code, finding.pointer)
        for finding in validate(lamp_arm)
        if finding.severity is Severity.error
    ]
    assert errors == [(CYCLE, "/subassemblies/0/parent")]
    _, built = placed({"subassemblies": [subassembly("loop", parent="loop")]})
    assert built.refused
