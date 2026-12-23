# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's spec 006 checks: the per-build order state with the bench and sub-build-key
rules (FR-021 to FR-023)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity
from benchhand_core.record.model import Assembly, as_json
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from .assembly_steps_support import (
    ASSEMBLY_OPERATION,
    BENCH,
    CURE,
    HANGER,
    HOUSING,
    LID,
    PLACE,
    TAB,
    benched_steps,
    bond,
    codes,
    order,
    placed_and_facts,
    put,
    sourced,
    two_unit_record,
    unit_record,
    unit_steps,
)


def test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean() -> None:
    """#334 95999a32 SubBuildTests.test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean, its key
    half. Its cure hold is bhn-b120's. The install moves the finished hanger into the main build."""
    placed, facts = placed_and_facts(unit_record())
    operations = ops.normalize({"operations": unit_steps()})
    state = ops.sequence(operations, placed)
    assert (state.ground, state.floating) == (HOUSING, frozenset())
    main, hanger = state.builds[None], state.builds["hanger"]
    assert (main.base, [op.id for op in main.steps]) == (HOUSING, ["install-hanger"])
    assert (hanger.base, hanger.starting - {HANGER}) == (HANGER, frozenset())
    assert [op.id for op in hanger.steps] == ["bench-hanger", "bond-mag-a", "bond-mag-b"]
    assert hanger.members == {HANGER, "mag-a", "mag-b"}
    assert hanger.present == {HANGER, "mag-a", "mag-b"}
    assert (hanger.unit_installs, hanger.unit_installed) == (("install-hanger",), True)
    assert hanger.moved == {HANGER, "mag-a", "mag-b"}
    assert main.present == {HOUSING, HANGER, "mag-a", "mag-b"}
    report = ops.check_order(operations, placed, facts)
    assert report.findings == ()
    assert {row["outcome"] for row in report.outcomes} == {"pass"}
    assert report.outcome("assembly.order@op:bench-hanger")["outcome"] == "pass"


def test_the_bench_record_is_valid_against_the_schema() -> None:
    """#334 95999a32 SubBuildTests.test_the_bench_record_is_valid_against_the_schema, against record/assembly
    1.2.0. A place may take a part as well as a unit there, so #334's "an install names a sub-build" becomes "a
    bench names its sub-build"; "only a hold has a duration" becomes "only a hold or a bench has a fixture"."""
    for item in unit_steps():
        assert violations(ASSEMBLY_OPERATION, item) == [], item["id"]
    bare = {key: value for key, value in BENCH.items() if key != "sub_build"}
    assert violations(ASSEMBLY_OPERATION, bare) != [], "a bench names its sub-build"
    assert violations(ASSEMBLY_OPERATION, {**bond("mag-a"), "fixture": "bench jig"}) != []


def test_installing_a_sub_build_before_its_own_steps_finish_is_an_order_error() -> None:
    """#334 95999a32 SubBuildTests.test_installing_a_sub_build_before_its_own_steps_finish_is_an_order_error,
    without its cure hold (bhn-b120). #334's text named the pending steps; this one counts them."""
    bench, bond_a, bond_b, place = unit_steps()
    report = order([bench, bond_a, place, bond_b])
    [found] = [item for item in report.findings if item["code"] == ops.SUB_BUILD_UNFINISHED]
    assert found["obligation"] == "assembly.order@op:install-hanger"
    assert "before 1 of the unit's own steps" in found["measured"]["text"]
    assert report.outcome("assembly.order@op:install-hanger")["outcome"] == "fail"
    assert ops.SUB_BUILD_UNFINISHED not in codes(order(unit_steps()))


def test_a_part_used_in_two_sub_builds_is_an_error() -> None:
    """#334 95999a32 SubBuildTests.test_a_part_used_in_two_sub_builds_is_an_error. The tab unit has no bench, so
    it keeps #334's inferred base (phase-2 design D2). #334's text named the magnet and the hanger; this one says
    which builds, and the step is the subject."""
    tab = {**bond("mag-b", "tab"), "id": "bond-tab", "into": TAB}
    install_tab = {**PLACE, "id": "install-tab", "part": "tab"}
    report = order([*unit_steps(), tab, install_tab], unit_record(extra=(TAB,)))
    assert codes(report) == [ops.SUB_BUILD_SHARED]
    [found] = report.findings
    assert found["obligation"] == "assembly.order@op:bond-tab"
    assert "in its sub-build that another sub-build also uses" in found["measured"]["text"]
    assert codes(order(unit_steps())) == []


def test_a_main_build_install_of_a_unit_member_is_shared() -> None:
    """#334's claims: the main build claims what it installs, so installing a hanger magnet there shares it. The
    hanger's install has moved the magnet into the main build already, so the insert also installs it twice."""
    insert = {**bond("mag-a"), "id": "insert-mag", "kind": "insert", "into": HOUSING}
    del insert["sub_build"]
    report = order([*unit_steps(), insert])
    assert codes(report, "insert-mag") == ["assembly.installed_twice", ops.SUB_BUILD_SHARED]
    [shared] = [item for item in report.findings if item["code"] == ops.SUB_BUILD_SHARED]
    assert "in the main build that another sub-build also uses" in shared["measured"]["text"]


def test_install_names_a_sub_build_that_exists() -> None:
    """#334 95999a32 SubBuildTests.test_install_names_a_sub_build_that_exists_and_every_sub_build_is_installed,
    its sub_build_unknown half. Its never-installed and installed-twice halves are the two tests after this one."""
    report = order([*unit_steps(), {**PLACE, "id": "install-lid", "part": "lid"}])
    assert codes(report) == [ops.SUB_BUILD_UNKNOWN]
    assert report.outcome("assembly.order@op:install-lid")["outcome"] == "fail"
    assert ops.SUB_BUILD_UNKNOWN not in codes(order(unit_steps()))


def test_an_occurrence_named_like_a_sub_build_is_not_its_install() -> None:
    """#334 95999a32 SubBuildTests.test_an_occurrence_named_like_a_sub_build_is_not_its_install: `@hanger` is an
    occurrence, `hanger` the unit, so inserting `@hanger` leaves the unit uninstalled until its place."""
    record = unit_record()
    record["occurrences"].append({"id": "hanger", "PN": LID})
    record["subassemblies"][0]["occurrences"] = ["@hanger"]
    pin = {
        "id": "insert-pin",
        "kind": "insert",
        "part": "@hanger",
        "into": HOUSING,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["pin_bore"]},
    }
    bench, bond_a, bond_b, place = unit_steps()
    missing = order([bench, bond_a, bond_b, pin], record)
    assert codes(missing) == [ops.SUB_BUILD_NOT_INSTALLED]
    report = order([bench, bond_a, bond_b, pin, place], record)
    assert report.findings == ()
    state = ops.sequence(
        ops.normalize({"operations": [bench, bond_a, bond_b, pin, place]}), placed_and_facts(record)[0]
    )
    assert state.builds["hanger"].unit_installs == ("install-hanger",)


@pytest.mark.parametrize("benched", [True, False])
def test_a_mistyped_bench_receiver_leaves_its_step_unknown(benched: bool) -> None:
    """#334 95999a32 SubBuildTests.test_a_mistyped_bench_receiver_leaves_its_step_unknown, with a bench step and,
    as #334 has it, without one: a sub-build with no bench keeps #334's inferred base (phase-2 design D2)."""
    bench, bond_a, bond_b, place = unit_steps()
    steps = [*([bench] if benched else []), {**bond_a, "into": "TST-9999"}, bond_b, place]
    placed, facts = placed_and_facts(unit_record())
    operations = ops.normalize({"operations": steps})
    hanger = ops.sequence(operations, placed).builds["hanger"]
    assert hanger.base == HANGER
    assert "TST-9999" not in hanger.members
    report = ops.check_order(operations, placed, facts)
    assert report.outcome("assembly.order@op:bond-mag-a")["outcome"] == "unknown"
    assert report.findings == ()
    # Fail closed: the unknown step still blocks the record in validate, at its own step.
    assert report.unresolved == ("bond-mag-a",)
    [found] = ops.validator_findings({"operations": steps}, placed, facts)
    assert (found.code, found.severity, found.subject) == (ops.STEP_REFERENCE, Severity.error, "bond-mag-a")
    assert "TST-9999" not in found.message


@pytest.mark.parametrize(
    "item",
    [
        pytest.param(
            {**bond("mag-a"), "duration": {"status": "unknown", "reason": "r"}}, id="duration on a join"
        ),
        pytest.param({**bond("mag-a"), "sub_build": "Hanger"}, id="sub-build id"),
        pytest.param(
            {key: value for key, value in BENCH.items() if key != "sub_build"}, id="bench, no sub-build"
        ),
        pytest.param({**BENCH, "into": HOUSING}, id="bench with a receiver"),
        pytest.param({**bond("mag-a"), "orientation": [0, 0, 1]}, id="orientation on a join"),
        pytest.param({**bond("mag-a"), "retained_by": ["bond-mag-b"]}, id="retained_by on a join"),
        pytest.param({**PLACE, "closes": ["@mag-a"]}, id="closes on a place"),
        pytest.param({**PLACE, "torque": {"status": "unknown", "reason": "r"}}, id="torque on a place"),
        pytest.param({**CURE, "cure": {"temperature": sourced(23, "deg_C")}}, id="cure without a time"),
        pytest.param(
            {**CURE, "cure": {**CURE["cure"], "pot_life": sourced(1, "h")}}, id="cure, extra figure"
        ),
        pytest.param({**CURE, "cure": "24 h"}, id="cure not a mapping"),
        pytest.param({**CURE, "duration": 24}, id="duration not a fact"),
        pytest.param({**CURE, "orientation": [0, 0, 0]}, id="zero orientation"),
        pytest.param({**CURE, "into": HOUSING}, id="hold with a receiver"),
        pytest.param({key: v for key, v in CURE.items() if key != "duration"}, id="hold, no duration"),
    ],
)
def test_bench_operations_are_normalized_strictly(item: dict[str, Any]) -> None:
    """#334 95999a32 SubBuildTests.test_bench_operations_are_normalized_strictly: its "duration on a join",
    "cure without a time" and "sub-build id" cases, then record/assembly 1.2.0's per-kind fields. #334's "install of
    a part" doesn't apply (a place takes a part), and "install inside a sub-build" is a validate finding now (FR-023,
    test_a_unit_installed_into_an_open_sub_build_is_nested)."""
    with pytest.raises(ops.OperationsError):
        ops.normalize({"operations": [item]})


def test_place_and_bench_steps_normalize_with_their_sub_build() -> None:
    bench, bond_a, _bond_b, place = ops.normalize({"operations": unit_steps()}).items
    assert (bench.kind, bench.part, bench.sub_build, bench.installs) == ("bench", HANGER, "hanger", False)
    assert (bond_a.sub_build, bond_a.installs_unit) == ("hanger", False)
    assert (place.sub_build, place.installs, place.installs_unit) == (None, True, True)
    assert ops.travels(place) and not ops.travels(bench)


@pytest.mark.parametrize(
    ("steps", "record", "step", "measured"),
    [
        pytest.param(
            [dict(BENCH), bond("mag-a"), {**BENCH, "id": "bench-again"}, bond("mag-b"), dict(PLACE)],
            unit_record(),
            "bench-again",
            "a second bench step",
            id="two bench steps for one unit",
        ),
        pytest.param(
            [bond("mag-a"), dict(BENCH), bond("mag-b"), dict(PLACE)],
            unit_record(),
            "bench-hanger",
            "isn't the first step of its sub-build",
            id="a bench that isn't first in its unit",
        ),
        pytest.param(
            [{**BENCH, "part": "@mag-a"}, bond("mag-a"), bond("mag-b"), dict(PLACE)],
            unit_record(),
            "bench-hanger",
            "installs the occurrence the bench step names as the base",
            id="a bench whose part its build installs",
        ),
        pytest.param(
            unit_steps(),
            unit_record(role="context"),
            "bench-hanger",
            "doesn't resolve to the product role",
            id="a bench whose part resolves to context",
        ),
    ],
)
def test_a_bench_that_breaks_a_rule_is_misplaced(
    steps: list[dict[str, Any]], record: dict[str, Any], step: str, measured: str
) -> None:
    """FR-021, US4 scenario 2. Each case breaks one rule, and the finding about it says which."""
    report = order(steps, record)
    mine = [item for item in report.findings if item["subject"] == {"assembly_operation": step}]
    assert ops.BENCH_MISPLACED in {item["code"] for item in mine}
    assert any(measured in item["measured"]["text"] for item in mine), [item["measured"] for item in mine]
    assert report.outcome(f"assembly.order@op:{step}")["outcome"] == "fail"
    clean = order(unit_steps())
    assert not any(measured in item["measured"]["text"] for item in clean.findings)


def test_two_bench_steps_leave_the_first_one_passing() -> None:
    report = order([dict(BENCH), bond("mag-a"), {**BENCH, "id": "bench-again"}, bond("mag-b"), dict(PLACE)])
    assert codes(report, "bench-hanger") == []
    assert codes(report, "bench-again") == [ops.BENCH_MISPLACED, ops.BENCH_MISPLACED]


def test_a_bench_whose_sub_build_names_no_subassembly_is_unknown() -> None:
    """FR-021: the `jig` unit builds no record subassembly."""
    steps = [
        {**BENCH, "sub_build": "jig"},
        bond("mag-a", "jig"),
        bond("mag-b", "jig"),
        {**PLACE, "part": "jig"},
    ]
    report = order(steps)
    assert codes(report) == [ops.BENCH_SUBASSEMBLY_UNKNOWN]
    assert codes(report, "bench-hanger") == [ops.BENCH_SUBASSEMBLY_UNKNOWN]
    assert codes(order(unit_steps())) == []


def test_a_bench_step_without_the_records_roles_is_unknown_never_passed() -> None:
    """Fail closed: with no roles or subassemblies given, the bench step's own rules can't be decided."""
    report = order(unit_steps(), facts=False)
    assert report.findings == ()
    row = report.outcome("assembly.order@op:bench-hanger")
    assert (row["outcome"], row["uncertainty"]) == ("unknown", ops.UNDECIDED_BENCH)


def test_a_refused_inventory_gives_no_build_state() -> None:
    """`@mag-a` in two subassemblies refuses the inventory, which may resolve a reference to a guess: every step
    and the product are unknown, and the misplaced bench gives no finding."""
    record = unit_record()
    record["subassemblies"].append({"id": "spare", "title": "Spare", "occurrences": ["@mag-a"]})
    placed, _ = inventory(Assembly.model_validate(record), {})
    assert placed.refused
    bench, bond_a, bond_b, place = unit_steps()
    report = ops.check_order(ops.normalize({"operations": [bond_a, bench, bond_b, place]}), placed)
    assert report.findings == ()
    assert {row["outcome"] for row in report.outcomes} == {"unknown"}
    assert report.outcome(ops.PRODUCT_ORDER)["uncertainty"] == ops.REFUSED_BUILDS


def test_validate_gives_a_build_finding_at_its_step_quoting_no_record_value() -> None:
    bench, bond_a, bond_b, place = unit_steps()
    record = {**unit_record(), "operations": [bond_a, bench, bond_b, place]}
    placed, facts = placed_and_facts(record)
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity, found.path) == (
        ops.BENCH_MISPLACED,
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/1", "bench-hanger")
    for value in ("bench-hanger", "hanger", HANGER, HOUSING, "mag-"):
        assert value not in found.message
        assert value not in (found.action or "")


def test_the_main_build_keeps_the_pins_base_on_the_lamp_arm_record(lamp_arm: Path) -> None:
    """FR-022 on the lamp-arm record, which has no sub-build: the pin's base is the first occurrence its steps name
    that no step installs. heat_set_base_bushing, the first step, sets LMP-0008 into LMP-0001, which no step
    installs."""
    read = read_record(lamp_arm)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts)
    operations = ops.normalize(as_json(read.assembly))
    state = ops.sequence(operations, placed)
    assert list(state.builds) == [None]
    assert state.ground == state.builds[None].base == "LMP-0001"
    installed = {step.part for step in state.steps if step.operation.installs}
    assert state.floating == frozenset(placed.occurrences) - installed - {"LMP-0001"}
    assert state.builds[None].starting == state.base


def test_the_main_build_keeps_the_pins_base_with_two_units() -> None:
    """FR-022 on a record with two units: the main build's base is the one the pin infers from the main build's
    own steps, judged as the pin judges a record with no sub-build."""
    record, steps = two_unit_record()
    placed, facts = placed_and_facts(record)
    state = ops.sequence(ops.normalize({"operations": steps}), placed)
    main_only = ops.sequence(
        ops.normalize({"operations": [s for s in steps if "sub_build" not in s]}), placed
    )
    assert list(main_only.builds) == [None]
    assert state.ground == state.builds[None].base == main_only.ground == HOUSING
    assert (state.builds["hanger"].base, state.builds["tab"].base) == (HANGER, TAB)
    assert state.floating == frozenset()
    assert ops.check_order(ops.normalize({"operations": steps}), placed, facts).findings == ()


def arm_places() -> list[dict[str, Any]]:
    """The arm unit's places of its upper link onto the lower link and of its head onto the upper link: the lamp-arm
    record has no step that installs them."""
    return [
        {**put("place_upper_link", "LMP-0003", into="LMP-0002"), "sub_build": "arm_sub"},
        {**put("place_head", "LMP-0004", into="LMP-0003"), "sub_build": "arm_sub"},
    ]


def hundred_steps(assembly: dict[str, Any]) -> list[dict[str, Any]]:
    """The benched lamp-arm steps, padded with inspections of the base to 100 steps. The unit places its upper link
    and head first, so no member of it floats beside its base (FR-023)."""
    bench, *rest = benched_steps(assembly)
    steps = [bench, *arm_places(), *rest]
    looks = [
        {
            "id": f"look_{n}",
            "kind": "inspect",
            "part": "LMP-0001",
            "acceptance": {"kind": "inspected", "features": ["base"]},
        }
        for n in range(100 - len(steps))
    ]
    return [*steps, *looks]


def test_validate_on_a_hundred_step_record_finds_nothing_in_its_operations(lamp_arm: Path) -> None:
    """A synthetic 100-step assembly (plan.md, Performance Goals) validates with no finding on its operations."""
    path = lamp_arm / documents.ASSEMBLY.path
    assembly = yaml.safe_load(path.read_text(encoding="utf-8"))
    assembly["operations"] = hundred_steps(assembly)
    assert len(assembly["operations"]) == 100
    path.write_text(yaml.safe_dump(assembly, sort_keys=False), encoding="utf-8")
    found = validate(lamp_arm)
    assert not [item for item in found if (item.pointer or "").startswith("/operations")]
