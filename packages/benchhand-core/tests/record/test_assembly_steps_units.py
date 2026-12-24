# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's unit installation in builds (FR-023, FR-024) and its findings in validate."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity
from benchhand_core.record.model import Assembly
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import inventory

from .assembly_steps_support import (
    ASSEMBLY_OPERATION,
    BENCH,
    FASTEN_MOUNT,
    HANGER,
    HOUSING,
    MAGNET,
    MOUNT,
    PLACE,
    TAB,
    bond,
    codes,
    distinct_record,
    existing_part,
    look,
    order,
    placed_and_facts,
    two_unit_record,
    unit_record,
    unit_steps,
)

# --------------------------------------------------------------------------- unit installation (FR-023, FR-024)

SCREW = "TST-0106"


def us4_steps() -> list[dict[str, Any]]:
    """User Story 4 scenario 1: the hanger's bench, its bonds, then a place of the unit that a later fasten into the
    hanger, a unit member, retains."""
    fasten = {
        "id": "fasten-hanger",
        "kind": "fasten",
        "part": SCREW,
        "into": HANGER,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["screw_head"]},
    }
    bench, bond_a, bond_b, place = unit_steps()
    return [bench, bond_a, bond_b, {**place, "retained_by": ["fasten-hanger"]}, fasten]


def test_us4_a_fasten_that_retains_a_placed_unit_runs_clean() -> None:
    """User Story 4 scenario 1: a bench step first in its sub-build, the unit's steps, then a place of the
    sub-build id that a later fasten retains, gives no finding. The place moves the hanger and its magnets into the
    main build, so the fasten into the hanger finds it in place. Before bhn-jv5p the members stayed on the bench
    and the fasten failed `assembly.into_absent`."""
    steps = us4_steps()
    for item in steps:
        assert violations(ASSEMBLY_OPERATION, item) == [], item["id"]
    record = {**unit_record(extra=(SCREW,)), "operations": steps}
    report = order(steps, record)
    assert report.findings == ()
    assert {row["outcome"] for row in report.outcomes} == {"pass"}
    placed, facts = placed_and_facts(record)
    fasten = ops.sequence(ops.normalize(record), placed).steps[-1]
    assert {HANGER, "mag-a", "mag-b"} <= fasten.present
    assert ops.validator_findings(record, placed, facts) == []


def test_a_sub_build_that_no_step_installs_is_not_installed() -> None:
    """#334 95999a32 SubBuildTests.test_install_names_a_sub_build_that_exists_and_every_sub_build_is_installed,
    its "never installed" case (US4 scenario 3): it fails at the unit's last step, #334's cure-hanger, here
    bond-mag-b, as the cure hold is bhn-b120's."""
    bench, bond_a, bond_b, _place = unit_steps()
    report = order([bench, bond_a, bond_b])
    assert codes(report) == [ops.SUB_BUILD_NOT_INSTALLED]
    assert codes(report, "bond-mag-b") == [ops.SUB_BUILD_NOT_INSTALLED]
    assert report.outcome("assembly.order@op:bond-mag-b")["outcome"] == "fail"
    assert ops.SUB_BUILD_NOT_INSTALLED not in codes(order(unit_steps()))


def test_a_sub_build_of_only_its_bench_is_not_installed_at_its_bench() -> None:
    report = order([dict(BENCH)])
    assert ops.SUB_BUILD_NOT_INSTALLED in codes(report, "bench-hanger")


def test_a_unit_installed_twice_fails_at_its_second_install() -> None:
    """#334 95999a32 SubBuildTests.test_install_names_a_sub_build_that_exists_and_every_sub_build_is_installed,
    its "installed twice" case. The first install keeps passing."""
    report = order([*unit_steps(), {**PLACE, "id": "again"}])
    assert codes(report) == ["assembly.installed_twice"]
    assert codes(report, "again") == ["assembly.installed_twice"]
    assert report.outcome("assembly.order@op:again")["outcome"] == "fail"
    assert report.outcome("assembly.order@op:install-hanger")["outcome"] == "pass"


@pytest.mark.parametrize("enclosed", ["@mag-a", HANGER])
def test_a_main_closure_before_the_unit_install_fails_the_install_of_each_enclosed_member(
    enclosed: str,
) -> None:
    """#334 95999a32 SubBuildTests.test_a_main_closure_before_the_unit_install_fails_the_install_of_each_enclosed_
    member, a bench step added. The close passes: the install puts the member in place later."""
    lid = {"id": "close-lid", "kind": "close", "part": TAB, "into": HOUSING, "closes": [enclosed]}
    report = order([lid, *unit_steps()], unit_record(extra=(TAB,)))
    [found] = report.findings
    assert (found["code"], found["obligation"]) == (
        "assembly.closed_before_install",
        "assembly.order@op:install-hanger",
    )
    assert f"{enclosed.lstrip('@')}, which close-lid encloses" in found["measured"]["text"]
    assert report.outcome("assembly.order@op:close-lid")["outcome"] == "pass"


def test_an_uninstalled_subassembly_member_floats_in_its_sub_build() -> None:
    """#334 95999a32 SubBuildTests.test_an_uninstalled_subassembly_member_floats_in_its_sub_build, a bench step
    added: `assembly.never_installed` per build. #334's text named the sub-build; this one says "its sub-build"."""
    bench, bond_a, _bond_b, place = unit_steps()
    report = order([bench, bond_a, place])
    [found] = report.findings
    assert (found["code"], found["subject"]) == (
        "assembly.never_installed",
        {"PN": MAGNET, "occurrence": "@mag-b"},
    )
    assert "its sub-build has one base (the base is TST-0102)" in found["measured"]["text"]
    assert found["obligation"] == ops.PRODUCT_ORDER


@pytest.mark.parametrize(
    ("after", "code"),
    [
        pytest.param(False, ops.SUB_BUILD_NESTED, id="into the open hanger build"),
        pytest.param(True, ops.SUB_BUILD_UNFINISHED, id="after the hanger's install"),
    ],
)
def test_a_unit_installed_into_an_open_sub_build_is_nested(after: bool, code: str) -> None:
    """FR-023: the tab unit installed by a step of the hanger build while that build is still open. After the
    hanger's own install, the step is that install's `assembly.sub_build_unfinished` instead."""
    record, steps = two_unit_record()
    *built, place_hanger, _install_tab = steps
    nested = {**PLACE, "id": "install-tab", "part": "tab", "into": HANGER, "sub_build": "hanger"}
    ordered = [*built, place_hanger, nested] if after else [*built, nested, place_hanger]
    report = order(ordered, record)
    at = "install-hanger" if after else "install-tab"
    assert code in codes(report, at)
    assert (ops.SUB_BUILD_NESTED in codes(report)) is not after
    assert ops.SUB_BUILD_NESTED not in codes(order(steps, record))
    if not after:
        state = ops.sequence(ops.normalize({"operations": ordered}), placed_and_facts(record)[0])
        assert {TAB, "clip"} <= state.builds["hanger"].present


@pytest.mark.parametrize(
    "step",
    [
        pytest.param(look("look-hanger", "hanger"), id="inspect"),
        pytest.param(
            {
                "id": "look-hanger",
                "kind": "disassemble",
                "part": "hanger",
                "into": HOUSING,
                "direction": [0, 0, 1],
            },
            id="disassemble",
        ),
    ],
)
def test_a_sub_build_id_as_the_part_of_a_non_installing_kind_is_part_kind(step: dict[str, Any]) -> None:
    """FR-024: a sub-build id may be the part of place and the joining kinds only. The id is read as the unit's,
    never as a reference that names no occurrence, so the step fails rather than staying unknown."""
    report = order([*unit_steps(), step])
    assert codes(report, "look-hanger") == [ops.SUB_BUILD_PART_KIND]
    assert report.outcome("assembly.order@op:look-hanger")["outcome"] == "fail"
    assert report.unresolved == ()
    assert ops.SUB_BUILD_PART_KIND not in codes(order(us4_steps(), unit_record(extra=(SCREW,))))


def test_a_bench_on_a_sub_build_id_is_part_kind() -> None:
    report = order([{**BENCH, "part": "hanger"}, bond("mag-a"), bond("mag-b"), dict(PLACE)])
    assert ops.SUB_BUILD_PART_KIND in codes(report, "bench-hanger")


def joined_unit(
    child: str, verify: bool = True, parent: str = HOUSING
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The hanger unit installed by a fasten whose `verify_joint` names a fixed joint of `parent` (the housing) and
    `child`."""
    joint = {
        "id": "J-001",
        "type": "fixed",
        "parent": parent,
        "child": child,
        "axis": [0, 0, 1],
        "origin": [0, 0, 0],
        "min": 0,
        "max": 0,
        "nominal": 0,
    }
    fasten = {
        "id": "fasten-unit",
        "kind": "fasten",
        "part": "hanger",
        "into": HOUSING,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["screw_head"]},
        **({"verify_joint": "J-001"} if verify else {}),
    }
    bench, bond_a, bond_b, _place = unit_steps()
    return {**unit_record(), "joints": [joint]}, [bench, bond_a, bond_b, fasten]


@pytest.mark.parametrize(
    ("child", "verify", "found"),
    [
        pytest.param("@mag-a", True, [ops.SUB_BUILD_JOINT_END], id="a magnet as the part end"),
        pytest.param(HANGER, True, [], id="the base as the part end"),
    ],
)
def test_a_fasten_that_installs_a_unit_joins_it_at_its_base(
    child: str, verify: bool, found: list[str]
) -> None:
    """FR-024: when a joining step's part is a sub-build id, the joint's part end is the unit's base. The joint the
    fasten verifies has its part end as its child, the order the record's joints keep (parent receives, child is
    installed)."""
    record, steps = joined_unit(child, verify)
    assert codes(order(steps, record), "fasten-unit") == found


@pytest.mark.parametrize(
    ("parent", "found"),
    [
        pytest.param(
            "@mag-a", [ops.SUB_BUILD_JOINT_END], id="another member of the unit as the receiver end"
        ),
        pytest.param(HOUSING, [], id="the housing outside the unit as the receiver end"),
    ],
)
def test_a_fasten_that_installs_a_unit_needs_its_joint_parent_outside_the_unit(
    parent: str, found: list[str]
) -> None:
    """FR-024: the joint's parent is the receiver end. The base as its child, a joint whose parent is another member
    of the unit joins the unit to itself and holds nothing to the receiver, so the step fails, in validate too."""
    record, steps = joined_unit(HANGER, parent=parent)
    assert codes(order(steps, record), "fasten-unit") == found
    document = {**record, "operations": steps}
    placed, facts = placed_and_facts(document)
    mine = [item.code for item in ops.validator_findings(document, placed, facts)]
    assert [code for code in mine if code == ops.SUB_BUILD_JOINT_END] == found


UNSHOWN_END = (
    "the step names no joint of the record, so its unit's base can't be shown to be the joint's part end"
)


def no_joint(steps: list[dict[str, Any]]) -> None:
    del steps[-1]["verify_joint"]


def unknown_joint(steps: list[dict[str, Any]]) -> None:
    steps[-1]["verify_joint"] = "J-404"


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(no_joint, id="no verify_joint"),
        pytest.param(unknown_joint, id="a joint the record lacks"),
    ],
)
def test_a_unit_joining_step_that_shows_no_joint_fails_its_joint_end(
    change: Callable[[list[dict[str, Any]]], None],
) -> None:
    """FR-024 fails closed: a fasten that installs a unit and names no joint of the record can't show its part end
    is the unit's base, so it gives `assembly.sub_build_joint_end` with its own fixed text, in validate too."""
    record, steps = joined_unit(HANGER)
    change(steps)
    report = order(steps, record)
    assert codes(report, "fasten-unit") == [ops.SUB_BUILD_JOINT_END]
    [item] = [item for item in report.findings if item["code"] == ops.SUB_BUILD_JOINT_END]
    assert item["measured"]["text"] == UNSHOWN_END
    document = {**record, "operations": steps}
    placed, facts = placed_and_facts(document)
    [mine] = [
        item
        for item in ops.validator_findings(document, placed, facts)
        if item.code == ops.SUB_BUILD_JOINT_END
    ]
    assert (mine.severity, mine.subject, mine.message) == (Severity.error, "fasten-unit", UNSHOWN_END)
    assert "J-404" not in mine.message


def test_a_unit_joining_step_without_the_records_joints_is_unknown_never_passed() -> None:
    """FR-024, fail closed: without the record's joints, the joint a unit-installing fasten verifies may not have the
    unit's base as its part end, so its order outcome is unknown with no finding."""
    record, steps = joined_unit("@mag-a")
    report = order(steps, record, facts=False)
    assert codes(report, "fasten-unit") == []
    row = report.outcome("assembly.order@op:fasten-unit")
    assert (row["outcome"], row["uncertainty"]) == (
        "unknown",
        "the record's joints weren't given, so whether the joint the unit-installing step verifies has the unit's "
        "base as its part end is unknown",
    )


@pytest.mark.parametrize(
    ("steps", "code", "step"),
    [
        pytest.param(unit_steps()[:3], ops.SUB_BUILD_NOT_INSTALLED, "bond-mag-b", id="not installed"),
        pytest.param(
            [*unit_steps(), {**PLACE, "id": "again"}], "assembly.installed_twice", "again", id="twice"
        ),
        pytest.param(
            [*unit_steps(), look("look-hanger", "hanger")], ops.SUB_BUILD_PART_KIND, "look-hanger", id="kind"
        ),
        pytest.param(
            [{**BENCH, "part": MOUNT}, bond("mag-a"), bond("mag-b"), dict(PLACE)],
            ops.EXISTING_BASE,
            "bench-hanger",
            id="existing base",
        ),
        pytest.param(
            [dict(BENCH), {**bond("mag-a"), "into": MOUNT}, bond("mag-b"), dict(PLACE)],
            ops.EXISTING_MEMBER,
            "bond-mag-a",
            id="existing member",
        ),
        pytest.param(
            [*unit_steps(), FASTEN_MOUNT], ops.EXISTING_INSTALLED, "fasten-mount", id="existing installed"
        ),
    ],
)
def test_validate_gives_each_installation_rule_at_its_step_quoting_no_record_value(
    steps: list[dict[str, Any]], code: str, step: str
) -> None:
    """Each installation finding is an error at its step's pointer, the step in its subject only: its message and
    action name no step id, PN, occurrence, sub-build or joint."""
    record = distinct_record(steps)
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    found = [
        item for item in ops.validator_findings(record, placed, ops.build_facts(assembly, parts, placed))
    ]
    [mine] = [item for item in found if item.code == code]
    index = [item["id"] for item in steps].index(step)
    assert (mine.severity, mine.path, mine.pointer, mine.subject) == (
        Severity.error,
        documents.ASSEMBLY.path,
        f"/operations/{index}",
        step,
    )
    values = (*(item["id"] for item in steps), "hanger", HOUSING, HANGER, MAGNET, MOUNT, TAB, "mag-")
    for value in values:
        assert value not in mine.message
        assert value not in (mine.action or "")


def test_validate_gives_nested_and_joint_end_quoting_no_record_value() -> None:
    record, steps = two_unit_record()
    *built, place_hanger, _install_tab = steps
    nested = [*built, {**PLACE, "id": "install-tab", "part": "tab", "into": HANGER, "sub_build": "hanger"}]
    joined, joined_steps = joined_unit("@mag-a")
    for data, ordered, code, step in (
        (record, [*nested, place_hanger], ops.SUB_BUILD_NESTED, "install-tab"),
        (joined, joined_steps, ops.SUB_BUILD_JOINT_END, "fasten-unit"),
    ):
        document = {**data, "operations": ordered}
        placed, facts = placed_and_facts(document)
        [mine] = [item for item in ops.validator_findings(document, placed, facts) if item.code == code]
        assert (mine.severity, mine.subject) == (Severity.error, step)
        for value in (
            *(item["id"] for item in ordered),
            "hanger",
            "tab",
            HOUSING,
            HANGER,
            TAB,
            "J-001",
            "mag-",
        ):
            assert value not in mine.message
            assert value not in (mine.action or "")
