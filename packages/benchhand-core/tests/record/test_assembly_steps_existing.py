# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's existing equipment in builds (FR-007, FR-008)."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_core.record.finding import Severity
from benchhand_core.record.model import Assembly
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import inventory

from .assembly_steps_support import (
    BENCH,
    CLOSE_LID,
    FASTEN_MOUNT,
    HANGER,
    HOUSING,
    LID,
    MAIN_ONLY,
    MOUNT,
    PLACE,
    TAB,
    bond,
    codes,
    distinct_record,
    existing_order,
    existing_part,
    look,
    mounted,
    order,
    put,
    unit_steps,
)


def test_existing_equipment_stays_in_the_main_build_and_off_the_bench() -> None:
    """#334 95999a32 SubBuildTests.test_existing_equipment_stays_in_the_main_build_and_off_the_bench, its order
    half: the mount the hanger's subassembly lists is no member of the hanger build and no base, and floats
    nowhere. Spec 006 FR-007 differs from #334 in one point: existing equipment is in place from the start of every
    build, the sub-build's too. #334's access half, which kept it off the bench, is the access check's."""
    record = mounted(in_hanger=True)
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    facts = ops.build_facts(assembly, parts, placed)
    assert facts.existing == {MOUNT}
    operations = ops.normalize({"operations": unit_steps()})
    state = ops.sequence(operations, placed, facts.existing)
    hanger = state.builds["hanger"]
    assert MOUNT not in hanger.members
    assert MOUNT not in hanger.moved
    assert MOUNT in state.base
    assert MOUNT in hanger.starting
    assert (state.ground, hanger.base) == (HOUSING, HANGER)
    assert ops.check_order(operations, placed, facts).findings == ()


def test_existing_equipment_is_never_the_main_builds_inferred_base() -> None:
    """FR-007: the first occurrence the main build names that no step installs is the mount, but the base is the
    housing."""
    steps = [put("place-tab", TAB, into=f"{MOUNT}"), put("place-lid", LID)]
    record = {
        **MAIN_ONLY,
        "subassemblies": [{"id": "main", "title": "Main", "parts": [HOUSING, TAB, LID, MOUNT]}],
    }
    report = existing_order(steps, record)
    assert report.findings == ()
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    state = ops.sequence(ops.normalize({"operations": steps}), placed, frozenset({MOUNT}))
    assert (state.ground, state.floating) == (HOUSING, frozenset())


def test_existing_equipment_as_a_bench_base_is_existing_base() -> None:
    """FR-007, FR-008: a bench on the mount names existing equipment as a base and benches it."""
    steps = [{**BENCH, "part": MOUNT}, bond("mag-a"), bond("mag-b"), dict(PLACE)]
    found = codes(existing_order(steps, mounted(in_hanger=True)), "bench-hanger")
    assert {ops.EXISTING_BASE, ops.EXISTING_INSTALLED} <= set(found)
    assert ops.EXISTING_BASE not in codes(existing_order(unit_steps(), mounted(in_hanger=True)))


def test_a_sub_build_step_naming_existing_equipment_is_a_sub_build_member() -> None:
    """FR-007: a hanger step that bonds a magnet onto the mount would make the mount a member of the unit."""
    steps = [dict(BENCH), {**bond("mag-a"), "into": MOUNT}, bond("mag-b"), dict(PLACE)]
    report = existing_order(steps, mounted())
    assert codes(report, "bond-mag-a") == [ops.EXISTING_MEMBER]
    assert codes(existing_order(unit_steps(), mounted())) == []


@pytest.mark.parametrize(
    ("step", "ident", "found"),
    [
        pytest.param(FASTEN_MOUNT, "fasten-mount", [ops.EXISTING_INSTALLED], id="fasten"),
        pytest.param({**CLOSE_LID, "part": MOUNT}, "close-lid", [ops.EXISTING_INSTALLED], id="close"),
    ],
)
def test_existing_equipment_as_a_joining_or_close_part_is_existing_installed(
    step: dict[str, Any], ident: str, found: list[str]
) -> None:
    """FR-008, #333's `existing.installed` narrowed (US4 scenario 5): only a place or a disassemble may move it.
    The step doesn't also install it twice: `existing.installed` says what is wrong."""
    steps = [put("place-tab", TAB), step]
    record = {
        **MAIN_ONLY,
        "subassemblies": [{"id": "main", "title": "Main", "parts": [HOUSING, TAB, LID, MOUNT]}],
    }
    assert codes(existing_order(steps, record), ident) == found


@pytest.mark.parametrize(
    ("removed", "found"),
    [
        pytest.param(False, ["assembly.installed_twice"], id="no disassemble"),
        pytest.param(True, [], id="after a disassemble"),
    ],
)
def test_a_place_of_existing_equipment_needs_an_earlier_disassemble(removed: bool, found: list[str]) -> None:
    """FR-008: existing equipment is in place from the start, so a place of it comes after a disassemble of it in
    the same build, or it installs it twice."""
    remove = {
        "id": "remove-mount",
        "kind": "disassemble",
        "part": MOUNT,
        "into": HOUSING,
        "direction": [0, 0, 1],
    }
    steps = [*([remove] if removed else []), put("replace-mount", MOUNT)]
    report = existing_order(steps, mounted())
    assert codes(report, "replace-mount") == found
    assert codes(report, "remove-mount") == []


ADJUST_MOUNT = {
    "id": "adjust-mount",
    "kind": "adjust",
    "part": MOUNT,
    "acceptance": {"kind": "adjusted", "features": ["face"]},
}


REMOVE_MOUNT = {
    "id": "remove-mount",
    "kind": "disassemble",
    "part": MOUNT,
    "into": HOUSING,
    "direction": [0, 0, 1],
}


@pytest.mark.parametrize(
    ("step", "ident"),
    [
        pytest.param(ADJUST_MOUNT, "adjust-mount", id="adjust"),
        pytest.param(look("look-mount", MOUNT), "look-mount", id="inspect"),
        pytest.param(
            {
                "id": "hold-mount",
                "kind": "hold",
                "part": MOUNT,
                "duration": {"status": "unknown", "reason": "not chosen"},
                "fixture": "bench jig",
                "orientation": [0, 0, 1],
            },
            "hold-mount",
            id="hold",
        ),
    ],
)
def test_existing_equipment_as_the_part_of_an_adjust_inspect_or_hold_is_operated(
    step: dict[str, Any], ident: str
) -> None:
    """FR-008 (lead ruling 2026-12-04, bhn-jv5p, bhn-b120): the build can't act on existing equipment, so an adjust,
    an inspect or a hold of it is `existing.equipment_operated`, an error with fixed text, and the step fails. It
    isn't also `assembly.part_absent` after a disassemble of it: the existing code says what is wrong."""
    report = existing_order([put("place-tab", TAB), step], mounted())
    assert codes(report, ident) == [ops.EXISTING_OPERATED]
    assert report.outcome(f"assembly.order@op:{ident}")["outcome"] == "fail"
    assert codes(existing_order([dict(REMOVE_MOUNT), step], mounted()), ident) == [ops.EXISTING_OPERATED]
    record = distinct_record([put("place-tab", TAB), step])
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    found = ops.validator_findings(record, placed, ops.build_facts(assembly, parts, placed))
    [mine] = [item for item in found if item.code == ops.EXISTING_OPERATED]
    assert (mine.severity, mine.pointer, mine.subject) == (Severity.error, "/operations/1", ident)
    assert mine.message == "the step names existing equipment as its part, which the build can't act on"
    assert MOUNT not in mine.message
    assert MOUNT not in (mine.action or "")


def test_a_place_after_a_disassemble_and_the_disassemble_of_existing_equipment_arent_operated() -> None:
    """FR-008: a disassemble of existing equipment, and a place of it after that, are the moves it allows."""
    report = existing_order([dict(REMOVE_MOUNT), put("replace-mount", MOUNT)], mounted())
    assert codes(report, "remove-mount") == codes(report, "replace-mount") == []
    assert codes(existing_order([dict(REMOVE_MOUNT)], mounted()), "remove-mount") == []


def test_without_part_records_no_occurrence_is_existing() -> None:
    """Existing equipment is a part record's fact: with none given, the mount is a product occurrence like any."""
    assert codes(order([put("replace-mount", MOUNT)], mounted()), "replace-mount") == []
