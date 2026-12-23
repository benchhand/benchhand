# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's tool envelopes (FR-053, FR-054) and declared interference (FR-030)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Assembly
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.rules.pose import net_pose

from .assembly_steps_support import (
    BENCH,
    CURE,
    ENVELOPE_FILE,
    HANGER,
    HOUSING,
    LID,
    MAGNET,
    PLACE,
    TAB,
    TOOL_NAME,
    TOOL_PART,
    bond,
    heat_set,
    interference,
    placed_and_facts,
    unit_record,
    with_tools,
)

OTHER_PART = "TST-7777"  # a part number the record doesn't hold


HANGER_AT = {"translation_mm": [10, 20, 30], "rotation": {"axis": [0, 0, 1], "angle_deg": 90}}


MAGNET_AT = {"translation_mm": [1, 2, 3]}


def envelope_record(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """The hanger subassembly turned 90 degrees about Z and moved, and `mag-a` moved inside it."""
    record = {**unit_record(placement=HANGER_AT), "operations": steps}
    record["occurrences"][0]["placement"] = MAGNET_AT
    return record


def holding_the_tool_part(record: dict[str, Any]) -> Inventory:
    """The inventory of `record`, whose parts now include the tool part (the other helpers hold no part record)."""
    placed, _ = inventory(Assembly.model_validate(record), {})
    return replace(placed, part_numbers=placed.part_numbers | {TOOL_PART})


def envelope_findings(*entries: dict[str, Any]) -> list[Finding]:
    record = envelope_record([with_tools(bond("mag-a"), *entries)])
    return ops.envelope_findings(record, holding_the_tool_part(record))


def test_envelope_part_a_part_the_record_holds_gives_no_finding() -> None:
    assert envelope_findings({"envelope_part": TOOL_PART}) == []


def test_envelope_part_an_entry_with_neither_envelope_field_gives_no_finding() -> None:
    assert envelope_findings({}) == []


def test_envelope_part_unknown_part_is_an_error_at_the_entry_quoting_no_value() -> None:
    [found] = envelope_findings({}, {"envelope_part": OTHER_PART})
    assert (found.code, found.severity, found.path) == (
        ops.ENVELOPE_PART_UNKNOWN,
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/0/tool_access/1/envelope_part", "bond-mag-a")
    for text in (found.message, found.action or ""):
        assert OTHER_PART not in text
        assert TOOL_NAME not in text
        assert "bond-mag-a" not in text


def test_envelope_conflict_an_entry_with_both_fields_is_an_error_at_the_entry_quoting_no_value() -> None:
    [found] = envelope_findings({"envelope": ENVELOPE_FILE, "envelope_part": TOOL_PART})
    assert (found.code, found.severity, found.path) == (
        ops.ENVELOPE_CONFLICT,
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/0/tool_access/0", "bond-mag-a")
    for text in (found.message, found.action or ""):
        assert TOOL_PART not in text
        assert TOOL_NAME not in text


def test_envelope_part_unknown_and_conflict_are_both_given_for_one_entry() -> None:
    both = {"envelope": ENVELOPE_FILE, "envelope_part": OTHER_PART}
    assert [found.code for found in envelope_findings(both)] == [
        ops.ENVELOPE_PART_UNKNOWN,
        ops.ENVELOPE_CONFLICT,
    ]


def test_envelope_findings_follow_step_order_and_skip_an_over_budget_inventory() -> None:
    steps = [with_tools(bond(name), {"envelope_part": OTHER_PART}) for name in ("mag-b", "mag-a")]
    record = envelope_record(steps)
    placed = holding_the_tool_part(record)
    assert [found.subject for found in ops.envelope_findings(record, placed)] == ["bond-mag-b", "bond-mag-a"]
    too_big = replace(placed, refused=True, size_refusal=placed_refusal())
    assert ops.envelope_findings(record, too_big) == []


def placed_refusal() -> Finding:
    """An over-budget refusal: the one a record with 32 nested subassemblies gets."""
    record = unit_record()
    above = "hanger"
    for index in range(40):
        record["subassemblies"].append({"id": f"n{index}", "title": "n", "parts": [LID], "parent": above})
        above = f"n{index}"
    refusal = inventory(Assembly.model_validate(record), {})[0].size_refusal
    assert refusal is not None
    return refusal


def test_envelope_placement_is_the_operated_occurrences_composed_placement() -> None:
    record = envelope_record([with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})])
    placed = holding_the_tool_part(record)
    [found] = ops.envelope_placements(record, placed)
    assert (found.step, found.entry, found.tool, found.occurrence) == ("bond-mag-a", 0, TOOL_NAME, "mag-a")
    assert found.placement == placed.placements["mag-a"]
    assert found.unplaced is None
    assert found.placement is not None
    assert len(found.placement) == 2  # the subassembly's placement, then the occurrence's
    pose = net_pose(found.placement)
    assert pose is not None
    assert not pose.identity
    # The hanger turns 90 degrees about Z (x, y -> -y, x), then moves by (10, 20, 30): (1, 2, 3) -> (8, 21, 33).
    assert [float(value) for value in pose.translation] == pytest.approx([8, 21, 33])


def only_entry(step: dict[str, Any], record: dict[str, Any] | None = None) -> Any:
    """The one envelope entry the single-tool `step` gives, over `record` (the envelope record by default)."""
    record = envelope_record([step]) if record is None else record
    [found] = ops.envelope_placements(record, holding_the_tool_part(record))
    return found


def test_envelope_placement_below_a_missing_parent_is_unplaced_never_a_partial_chain() -> None:
    steps = [with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})]
    record = {**unit_record(placement=HANGER_AT, parent="ghost"), "operations": steps}
    record["occurrences"][0]["placement"] = MAGNET_AT
    placed = holding_the_tool_part(record)
    assert len(placed.placements["mag-a"]) == 2  # the partial chain the reader must not return
    [found] = ops.envelope_placements(record, placed)
    assert found.placement is None
    assert found.unplaced == "incomplete_ancestry"
    assert found.occurrence == "mag-a"


def test_envelope_placement_below_a_parent_with_an_incomplete_chain_is_unplaced() -> None:
    steps = [with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})]
    record = {**unit_record(placement=HANGER_AT, parent="mid"), "operations": steps}
    record["subassemblies"].append({"id": "mid", "title": "Mid", "parts": [LID], "parent": "ghost"})
    found = only_entry(steps[0], record)
    assert (found.placement, found.unplaced) == (None, "incomplete_ancestry")


def test_envelope_placement_of_a_complete_nested_chain_stays_placed() -> None:
    steps = [with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})]
    record = {**unit_record(placement=HANGER_AT, parent="mid"), "operations": steps}
    record["subassemblies"].append({"id": "mid", "title": "Mid", "parts": [LID], "placement": MAGNET_AT})
    found = only_entry(steps[0], record)
    assert found.unplaced is None
    assert found.placement is not None
    assert len(found.placement) == 2


def test_envelope_placement_of_an_unresolved_bare_part_number_is_unplaced() -> None:
    found = only_entry(with_tools({**bond("mag-a"), "part": TOOL_PART}, {"envelope_part": TOOL_PART}))
    assert (found.placement, found.unplaced) == (None, "unresolved_part")


def test_envelope_placement_of_a_part_number_placed_several_times_is_unplaced() -> None:
    found = only_entry(with_tools({**bond("mag-a"), "part": MAGNET}, {"envelope_part": TOOL_PART}))
    assert (found.placement, found.unplaced) == (None, "ambiguous_part")


def test_envelope_placement_of_a_dangling_occurrence_is_unplaced_unresolved_part() -> None:
    """`@nowhere` names no occurrence: the part doesn't resolve, which is `unresolved_part`, not ambiguity."""
    found = only_entry(with_tools({**bond("mag-a"), "part": "@nowhere"}, {"envelope_part": TOOL_PART}))
    assert (found.placement, found.unplaced) == (None, "unresolved_part")


def test_envelope_placement_of_an_unknown_sub_build_is_unplaced_unknown_unit() -> None:
    found = only_entry(with_tools(dict(PLACE), {"envelope_part": TOOL_PART}))  # no step builds the hanger
    assert (found.placement, found.unplaced) == (None, "unknown_unit")


def test_envelope_placement_of_an_adjusted_unit_shaped_part_naming_nothing_is_unresolved() -> None:
    """An `adjust` step installs no unit: its unit-shaped `part` is an occurrence reference, not a sub-build."""
    step = {**bond("mag-a"), "kind": "adjust", "part": "ghost"}
    found = only_entry(with_tools(step, {"envelope_part": TOOL_PART}))
    assert (found.placement, found.unplaced) == (None, "unresolved_part")


def test_envelope_placement_gives_every_declared_entry_once_placed_or_not() -> None:
    placeable = {"envelope_part": TOOL_PART}
    step = with_tools({**bond("mag-a"), "part": "@nowhere"}, placeable, placeable)
    good = with_tools(bond("mag-b"), placeable)
    record = envelope_record([step, good])
    rows = ops.envelope_placements(record, holding_the_tool_part(record))
    assert [(row.step, row.entry, row.unplaced) for row in rows] == [
        ("bond-mag-a", 0, "unresolved_part"),
        ("bond-mag-a", 1, "unresolved_part"),
        ("bond-mag-b", 0, None),
    ]
    assert [row.placement is None for row in rows] == [True, True, False]


def test_envelope_placement_ignores_the_steps_path_and_approach() -> None:
    plain = with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})
    offset = with_tools(
        {**bond("mag-a"), "path": {"start": [0, 0, 25]}},
        {"envelope_part": TOOL_PART, "approach": [1, 0, 0]},
    )
    record = envelope_record([plain])
    placed = holding_the_tool_part(record)
    assert ops.normalize({"operations": [offset]}).items[0].path == ((0.0, 0.0, 25.0),)
    assert ops.envelope_placements(envelope_record([offset]), placed) == ops.envelope_placements(
        record, placed
    )


def test_envelope_placement_of_a_sub_build_id_is_the_units_base() -> None:
    unit = with_tools(dict(PLACE), {"envelope_part": TOOL_PART})
    record = envelope_record([dict(BENCH), bond("mag-a"), bond("mag-b"), unit])
    placed = holding_the_tool_part(record)
    [found] = ops.envelope_placements(record, placed)
    assert (found.step, found.occurrence) == ("install-hanger", HANGER)
    assert found.placement == placed.placements[HANGER]
    assert found.unplaced is None
    assert found.placement != placed.placements["mag-a"]  # the base carries no placement of its own


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        pytest.param("@mag-a", ("mag-a", True, None), id="an @ reference"),
        pytest.param("mag-a", ("", False, "unresolved_part"), id="a bare id"),
    ],
)
def test_envelope_placement_takes_a_bench_base_only_from_a_resolved_reference(
    base: str, expected: tuple[str, bool, str | None]
) -> None:
    """FR-021, FR-054: a bench part `@mag-a` resolves, so the unit's install is placed at mag-a's composed
    placement; a bare `mag-a` is never resolved, so the row stays with no placement, though an occurrence has that
    id (as `_unit_base` decides for declared_interference)."""
    unit = with_tools(dict(PLACE), {"envelope_part": TOOL_PART})
    record = envelope_record([{**BENCH, "part": base}, bond("mag-b"), unit])
    placed = holding_the_tool_part(record)
    [found] = ops.envelope_placements(record, placed)
    occurrence, has_placement, unplaced = expected
    assert (found.step, found.occurrence, found.unplaced) == ("install-hanger", occurrence, unplaced)
    assert found.placement == (placed.placements["mag-a"] if has_placement else None)


def test_envelope_placement_gives_one_row_per_tool_access_entry_in_step_order() -> None:
    steps = [
        with_tools(bond("mag-b"), {}, {"envelope_part": TOOL_PART}),
        bond("mag-a"),  # no tool_access: no row
    ]
    record = envelope_record(steps)
    rows = ops.envelope_placements(record, holding_the_tool_part(record))
    assert [(row.step, row.entry, row.occurrence) for row in rows] == [
        ("bond-mag-b", 0, "mag-b"),
        ("bond-mag-b", 1, "mag-b"),
    ]


def test_envelope_placement_of_an_entry_whose_part_names_no_occurrence_is_unplaced() -> None:
    step = with_tools({**bond("mag-a"), "part": "@nowhere"}, {"envelope_part": TOOL_PART})
    record = envelope_record([step])
    [found] = ops.envelope_placements(record, holding_the_tool_part(record))
    assert (found.placement, found.unplaced) == (None, "unresolved_part")


def test_envelope_placement_from_a_refused_inventory_gives_none() -> None:
    """`@mag-a` in two subassemblies refuses the inventory, so no placement is formed from it."""
    record = envelope_record([with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})])
    usable = holding_the_tool_part(record)
    assert len(ops.envelope_placements(record, usable)) == 1
    record["subassemblies"].append({"id": "spare", "title": "Spare", "occurrences": ["@mag-a"]})
    refused, _ = inventory(Assembly.model_validate(record), {})
    assert refused.refused
    assert ops.envelope_placements(record, refused) == ()


def test_envelope_placement_from_an_over_budget_inventory_gives_none() -> None:
    record = envelope_record([with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})])
    over = replace(holding_the_tool_part(record), refused=True, size_refusal=placed_refusal())
    assert ops.envelope_placements(record, over) == ()


def test_envelope_placement_of_steps_that_cannot_be_normalized_gives_none() -> None:
    step = with_tools(bond("mag-a"), {"envelope_part": TOOL_PART})
    record = envelope_record([step])
    placed = holding_the_tool_part(record)
    broken = envelope_record([{**step, "kind": "no_such_kind"}])
    assert len(ops.envelope_placements(record, placed)) == 1
    assert ops.envelope_placements(broken, placed) == ()
    assert ops.envelope_findings(broken, placed) == []


def test_declared_interference_gives_a_heat_sets_part_and_receiver() -> None:
    """FR-030: a `heat_set` declares exactly its (part, into) occurrence pair, in step order."""
    steps = [heat_set("@mag-b", ident="first"), heat_set("@mag-a", HOUSING, ident="second")]
    record = unit_record()
    assert interference(steps, record) == [
        ("first", "mag-b", HOUSING),
        ("second", "mag-a", HOUSING),
    ]


def test_declared_interference_gives_none_for_the_other_kinds() -> None:
    """FR-030: place, bench, hold, fasten and the rest declare none, beside the one heat_set that does."""
    fasten = {**bond("mag-a"), "id": "fasten-a", "kind": "fasten"}
    del fasten["sub_build"]
    steps = [BENCH, CURE, bond("mag-a"), PLACE, fasten, heat_set("@mag-b")]
    ops.normalize({"operations": steps})
    assert interference(steps) == [("heat-set", "mag-b", HOUSING)]


def test_declared_interference_resolves_a_sub_build_part_to_the_units_base() -> None:
    """FR-021, FR-030: a sub-build id as the part stands for the unit's base occurrence, the bench step's part."""
    steps = [BENCH, bond("mag-a"), heat_set("hanger")]
    assert interference(steps) == [("heat-set", HANGER, HOUSING)]


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        pytest.param("@mag-a", [("heat-set", "mag-a", HOUSING)], id="an @ reference"),
        pytest.param("mag-a", [], id="a bare id"),
    ],
)
def test_declared_interference_takes_a_bench_base_only_from_a_resolved_reference(
    base: str, expected: list[tuple[str, str, str]]
) -> None:
    """FR-021, FR-030: a bench part `@mag-a` resolves to the occurrence, so the unit's heat_set declares the pair; a
    bare `mag-a` is never resolved, so it gives no base and no guessed pair, though an occurrence has that id."""
    steps = [{**BENCH, "part": base}, bond("mag-b"), heat_set("hanger")]
    assert interference(steps) == expected


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param(
            {"acceptance": {"kind": ["flush"], "features": ["top_end"]}}, id="acceptance kind a list"
        ),
        pytest.param({"tool_access": 1}, id="tool_access not a list"),
    ],
)
def test_declared_interference_gives_none_for_a_field_of_the_wrong_shape(malformed: dict[str, Any]) -> None:
    """Fail closed: a step field of the wrong shape is a normalize error, so the reader gives no pair, though the
    same step with its fields well formed gives one."""
    assert interference([heat_set("@mag-a")]) == [("heat-set", "mag-a", HOUSING)]
    assert interference([{**heat_set("@mag-a"), **malformed}]) == []


def nested_too_deep(record: dict[str, Any]) -> None:
    """32 subassemblies nested below `main`: 33 levels, one past the default depth budget."""
    above = "main"
    for index in range(32):
        record["subassemblies"].append(
            {"id": f"nested{index}", "title": "Nested", "parts": [TAB], "parent": above}
        )
        above = f"nested{index}"


def shared_occurrence(record: dict[str, Any]) -> None:
    """One occurrence in two subassemblies: `assembly.occurrence` refuses the inventory."""
    record["subassemblies"][0]["occurrences"] = ["@mag-a"]


@pytest.mark.parametrize(
    ("refuse", "too_large"),
    [
        pytest.param(shared_occurrence, False, id="refused"),
        pytest.param(nested_too_deep, True, id="over budget"),
    ],
)
def test_declared_interference_gives_none_for_a_refused_or_over_budget_inventory(
    refuse: Callable[[dict[str, Any]], None], too_large: bool
) -> None:
    """Fail closed: an inventory that is refused, or past the size budget, has no resolvable occurrence, so no pair,
    though the same step gives one against a usable inventory."""
    steps = [heat_set("@mag-a")]
    assert interference(steps) == [("heat-set", "mag-a", HOUSING)]
    record = unit_record()
    refuse(record)
    placed, _ = inventory(Assembly.model_validate(record), {})
    assert (placed.refused, placed.too_large) == (True, too_large)
    assert ops.declared_interference({"operations": steps}, placed) == ()


@pytest.mark.parametrize(
    ("step", "blocking"),
    [
        pytest.param(heat_set("TST-9999"), ops.STEP_REFERENCE, id="a part that names no occurrence"),
        pytest.param(heat_set("@mag-a", "@nowhere"), ops.STEP_REFERENCE, id="a receiver that names none"),
        pytest.param(heat_set("ghost"), ops.SUB_BUILD_UNKNOWN, id="a sub-build that doesn't exist"),
    ],
)
def test_declared_interference_leaves_out_an_unresolvable_step_that_validate_blocks(
    step: dict[str, Any], blocking: str
) -> None:
    """A heat_set whose part or receiver isn't exactly one occurrence gives no pair, and validate gives its own error
    at that step, so the record never passes with the pair missing."""
    record = {**unit_record(), "operations": [heat_set("@mag-b", ident="good"), step]}
    placed, facts = placed_and_facts(record)
    assert [pair.step for pair in ops.declared_interference(record, placed)] == ["good"]
    blockers = [
        found for found in ops.validator_findings(record, placed, facts) if found.subject == step["id"]
    ]
    assert blocking in [found.code for found in blockers]
    assert all(found.severity is Severity.error for found in blockers)
