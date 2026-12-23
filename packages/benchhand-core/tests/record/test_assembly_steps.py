# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's spec 006 checks: the per-build order state with the bench and sub-build-key
rules (FR-021 to FR-023); and unit installation and existing equipment in builds (FR-007, FR-008, FR-023, FR-024).

The build and installation cases port prototype #334's SubBuildTests (skills/cad-record/tests/
test_assembly_operations.py at merge 95999a32), rewritten to the plan (research R13): a `bench` step opens each
sub-build, and #334's `install` is `place`. Only case data is copied: TST part numbers and synthetic step names, under
the prototype's MPL-2.0, the licence of this repository, with no personal data. No test fetches or runs prototype
code. The finding text names no record value, so #334's assertions on its text become assertions on the finding's
step."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_core.record import documents
from benchhand_core.record.contracts import schema
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Assembly, Interfaces, Part, as_json
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules import step_fields
from benchhand_core.record.rules.assembly import TOO_LARGE, Inventory, inventory
from benchhand_core.record.rules.pose import net_pose
from benchhand_core.record.rules.steps import (
    access,
    build_rules,
    model,
    normalize,
    placement,
    sequence,
    step_rules,
)
from benchhand_core.record.rules.steps import order as order_module
from benchhand_core.record.store import read_record
from benchhand_core.record.units import Unknown
from benchhand_core.record.validate import validate

from .test_record_validate import edit, us4_record

# --------------------------------------------------------------------------- builds (FR-021 to FR-023)

ASSEMBLY_OPERATION = "https://benchhand.dev/contracts/record/assembly.schema.json#/$defs/assembly_operation"
# #334 SubBuildTests' part numbers: the housing, the hanger and its magnets; and a tab and a lid beside them.
HOUSING, HANGER, MAGNET, TAB, LID = "TST-0101", "TST-0102", "TST-0103", "TST-0104", "TST-0105"
BENCH: dict[str, Any] = {"id": "bench-hanger", "kind": "bench", "part": HANGER, "sub_build": "hanger"}
# An open retainer (FR-017): it satisfies `assembly.place_unretained` and names no step, so it leaves every other rule
# as it was.
HELD: dict[str, Any] = {"status": "unknown", "reason": "the retaining joint isn't designed yet"}
# #334's INSTALL, an `install` of the hanger unit, as a `place` (research R13).
PLACE: dict[str, Any] = {
    "id": "install-hanger",
    "kind": "place",
    "part": "hanger",
    "into": HOUSING,
    "direction": [0, 0, -1],
    "acceptance": {"kind": "engaged", "features": ["hinge_pin"]},
    "retained_by": HELD,
}


def unit_record(extra: tuple[str, ...] = (), **hanger: Any) -> dict[str, Any]:
    """#334 SubBuildTests.inventory: the housing in `main`, and the hanger subassembly of the hanger and two
    magnets, which `hanger` adds fields to."""
    return {
        "occurrences": [{"id": name, "PN": MAGNET} for name in ("mag-a", "mag-b")],
        "subassemblies": [
            {"id": "main", "title": "Main", "parts": [HOUSING, *extra]},
            {
                "id": "hanger",
                "title": "Hanger",
                "parts": [HANGER],
                "occurrences": ["@mag-a", "@mag-b"],
                **hanger,
            },
        ],
        "joints": [],
    }


def placed_and_facts(record: dict[str, Any]) -> tuple[Inventory, ops.BuildFacts]:
    """The inventory of `record` with no part records, and the roles and subassemblies the bench rules read."""
    assembly = Assembly.model_validate(record)
    placed, _ = inventory(assembly, {})
    return placed, ops.build_facts(assembly, {}, placed)


def bond(magnet: str, build: str = "hanger") -> dict[str, Any]:
    """#334 SubBuildTests.bond: a magnet bonded into the hanger on the bench."""
    return {
        "id": f"bond-{magnet}",
        "kind": "join",
        "sub_build": build,
        "part": f"@{magnet}",
        "into": HANGER,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "flush", "features": ["magnet_face", "pocket_rim"]},
        "consumables": ["epoxy"],
    }


def unit_steps() -> list[dict[str, Any]]:
    """#334 SubBuildTests.items with a bench step first; its cure hold is bhn-b120's."""
    return [dict(BENCH), bond("mag-a"), bond("mag-b"), dict(PLACE)]


DATASHEET = {
    "kind": "datasheet",
    "reference": "Loctite EA 9466 TDS, cure schedule",
    "url": "https://example.com/ea9466.pdf",
    "accessed": "2026-11-24",
}


def sourced(value: float, units: str, sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """#334 SubBuildTests' `sourced`: a known quantity fact, from the adhesive's datasheet unless `sources` says."""
    return {
        "status": "known",
        "value": {"value": value, "units": units},
        "basis": "supplier_typical",
        "sources": [DATASHEET] if sources is None else sources,
    }


# #334 SubBuildTests.CURE: the hanger's cure hold, in the hanger sub-build.
CURE: dict[str, Any] = {
    "id": "cure-hanger",
    "kind": "hold",
    "sub_build": "hanger",
    "part": HANGER,
    "duration": sourced(24, "h"),
    "fixture": "bench cure jig",
    "orientation": [0, 0, 1],
    "cure": {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C")},
}


def order(
    steps: list[dict[str, Any]], record: dict[str, Any] | None = None, *, facts: bool = True
) -> ops.OrderReport:
    placed, built = placed_and_facts(record or unit_record())
    return ops.check_order(ops.normalize({"operations": steps}), placed, built if facts else None)


def codes(report: ops.OrderReport, step: str | None = None) -> list[str]:
    """The codes of the report's findings, or only of those about `step`."""
    return [
        found["code"]
        for found in report.findings
        if step is None or found["subject"] == {"assembly_operation": step}
    ]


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


def two_unit_record() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The hanger unit and a tab unit, each opened by a bench step and built before the main build's steps, so the
    first occurrence the whole list names that no step installs is the hanger, the hanger unit's base."""
    record = unit_record(extra=(LID,))
    record["occurrences"].append({"id": "clip", "PN": MAGNET})
    record["subassemblies"].append({"id": "tab", "title": "Tab", "parts": [TAB], "occurrences": ["@clip"]})
    tab = [
        {"id": "bench-tab", "kind": "bench", "part": TAB, "sub_build": "tab"},
        {**bond("clip", "tab"), "into": TAB},
    ]
    lid = {
        "id": "fasten-lid",
        "kind": "fasten",
        "part": LID,
        "into": HOUSING,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["head"]},
    }
    bench, bond_a, bond_b, place = unit_steps()
    steps = [bench, bond_a, bond_b, *tab, lid, place, {**PLACE, "id": "install-tab", "part": "tab"}]
    return record, steps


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


def benched_steps(assembly: dict[str, Any], base: str = "LMP-0002") -> list[dict[str, Any]]:
    """The lamp-arm steps with its arm built on the bench as the `arm_sub` unit on `base` and placed onto the base."""
    steps: list[dict[str, Any]] = assembly["operations"]
    base_bushing, arm = steps[0], steps[1:]
    bench = {"id": "bench_arm", "kind": "bench", "part": base, "sub_build": "arm_sub"}
    place = {
        "id": "place_arm",
        "kind": "place",
        "part": "arm_sub",
        "into": "LMP-0001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["base_pin"]},
        "retained_by": HELD,
    }
    return [bench, *({**step, "sub_build": "arm_sub"} for step in arm), base_bushing, place]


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


# --------------------------------------------------------------------------- fail closed


def edit_assembly(root: Path, change: Callable[[dict[str, Any]], None]) -> None:
    """Apply `change` to the record's parsed assembly.yaml and write it back."""
    path = root / documents.ASSEMBLY.path
    assembly = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(assembly)
    path.write_text(yaml.safe_dump(assembly, sort_keys=False), encoding="utf-8")


def bench_on(base: str) -> Callable[[dict[str, Any]], None]:
    def change(assembly: dict[str, Any]) -> None:
        assembly["operations"] = benched_steps(assembly, base)

    return change


def two_homes(assembly: dict[str, Any]) -> None:
    """`@ring-base` in base_sub as well as arm_sub: `assembly.occurrence` refuses the inventory."""
    assembly["subassemblies"][0]["occurrences"] = ["@ring-base"]


def too_deep(assembly: dict[str, Any]) -> None:
    """32 subassemblies nested below arm_sub: 33 levels, one past the default depth budget."""
    above = "arm_sub"
    for index in range(32):
        ident = f"nested{index}"
        assembly["subassemblies"].append(
            {"id": ident, "title": ident, "parts": ["LMP-0001"], "parent": above}
        )
        above = ident


@pytest.mark.parametrize(
    "base",
    [
        pytest.param("@nowhere", id="an occurrence that doesn't exist"),
        pytest.param("LMP-9999", id="a PN with no occurrence"),
        pytest.param("LMP-0011", id="a PN placed three times"),
    ],
)
def test_validate_gives_bench_misplaced_for_a_base_that_names_no_single_occurrence(
    lamp_arm: Path, base: str
) -> None:
    """FR-021 on a usable inventory: a bench step's base must resolve to a product occurrence, so one that names
    no single occurrence is misplaced, never left unknown. The message doesn't echo the reference."""
    edit_assembly(lamp_arm, bench_on(base))
    [found] = [item for item in validate(lamp_arm) if item.code == ops.BENCH_MISPLACED]
    assert (found.severity, found.path, found.pointer, found.subject) == (
        Severity.error,
        documents.ASSEMBLY.path,
        "/operations/0",
        "bench_arm",
    )
    for text in (found.message, found.action or ""):
        assert base not in text
        assert "bench_arm" not in text


@pytest.mark.parametrize(
    ("refuse", "blocking"),
    [
        pytest.param(two_homes, "assembly.occurrence", id="refused"),
        pytest.param(too_deep, TOO_LARGE, id="too large"),
    ],
)
def test_validate_leaves_an_unresolved_bench_base_to_the_refused_inventorys_own_error(
    lamp_arm: Path, refuse: Callable[[dict[str, Any]], None], blocking: str
) -> None:
    """A refused inventory, or one past the size budget, makes no build state: the bench step stays unknown, and
    the inventory's own error blocks the record."""

    def change(assembly: dict[str, Any]) -> None:
        bench_on("@nowhere")(assembly)
        refuse(assembly)

    edit_assembly(lamp_arm, change)
    found = validate(lamp_arm)
    assert blocking in {item.code for item in found if item.severity is Severity.error}
    assert not {ops.BENCH_MISPLACED, ops.STEP_REFERENCE} & {item.code for item in found}


def into_nothing(assembly: dict[str, Any]) -> None:
    assembly["operations"][0]["into"] = "TST-9999"


def part_nowhere(assembly: dict[str, Any]) -> None:
    assembly["operations"][1]["part"] = "@nowhere"


def ring_by_its_pn(assembly: dict[str, Any]) -> None:
    assembly["operations"][4]["part"] = "LMP-0011"


@pytest.mark.parametrize(
    ("change", "index", "step", "reference"),
    [
        pytest.param(
            into_nothing, 0, "heat_set_base_bushing", "TST-9999", id="a receiver PN with no occurrence"
        ),
        pytest.param(
            part_nowhere, 1, "heat_set_head_bushing", "@nowhere", id="an occurrence that doesn't exist"
        ),
        pytest.param(ring_by_its_pn, 4, "ring_base", "LMP-0011", id="a PN placed three times"),
    ],
)
def test_validate_refuses_a_step_whose_reference_names_no_single_occurrence(
    lamp_arm: Path, change: Callable[[dict[str, Any]], None], index: int, step: str, reference: str
) -> None:
    """Fail closed: the step's order is unknown, as at the pin, and validate blocks the record with
    `assembly.step_reference` at the step. Before it, validate gave this record no finding at all."""
    edit_assembly(lamp_arm, change)
    [found] = validate(lamp_arm)
    assert (found.code, found.severity, found.pointer, found.subject) == (
        ops.STEP_REFERENCE,
        Severity.error,
        f"/operations/{index}",
        step,
    )
    assert (found.message, found.action) == ops.VALIDATE_TEXT[ops.STEP_REFERENCE]
    assert reference not in found.message


def test_a_refused_inventory_leaves_an_unresolved_step_to_its_own_error(lamp_arm: Path) -> None:
    """A refused inventory may resolve a reference to a guess: its own error blocks, not `assembly.step_reference`."""

    def change(assembly: dict[str, Any]) -> None:
        two_homes(assembly)
        into_nothing(assembly)

    edit_assembly(lamp_arm, change)
    found = {item.code for item in validate(lamp_arm) if item.severity is Severity.error}
    assert "assembly.occurrence" in found
    assert ops.STEP_REFERENCE not in found


# --------------------------------------------------------------------------- validate text

MAIN_ONLY: dict[str, Any] = {
    "subassemblies": [{"id": "main", "title": "Main", "parts": [HOUSING, TAB, LID]}],
    "joints": [],
}


def put(ident: str, part: str, into: str = HOUSING, **extra: Any) -> dict[str, Any]:
    """A place step of `part` into `into`, held by an open retainer unless `extra` says otherwise."""
    return {
        "id": ident,
        "kind": "place",
        "part": part,
        "into": into,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["seat"]},
        "retained_by": HELD,
        **extra,
    }


def look(ident: str, part: str) -> dict[str, Any]:
    return {
        "id": ident,
        "kind": "inspect",
        "part": part,
        "acceptance": {"kind": "inspected", "features": ["face"]},
    }


CLOSE_LID = {"id": "close-lid", "kind": "close", "part": LID, "into": HOUSING, "closes": [TAB]}


@pytest.mark.parametrize(
    ("steps", "code", "step"),
    [
        pytest.param(
            [put("place-tab", TAB), put("place-tab-again", TAB)],
            "assembly.installed_twice",
            "place-tab-again",
            id="the same occurrence placed twice",
        ),
        pytest.param(
            [put("place-tab", TAB, into=LID), put("place-lid", LID)],
            "assembly.into_absent",
            "place-tab",
            id="into absent",
        ),
        pytest.param(
            [put("place-tab", TAB, predecessors=["nope"])],
            "assembly.predecessor_unknown",
            "place-tab",
            id="predecessor unknown",
        ),
        pytest.param(
            [put("place-tab", TAB, predecessors=["place-lid"]), put("place-lid", LID)],
            "assembly.order_impossible",
            "place-tab",
            id="order impossible",
        ),
        pytest.param(
            [look("look-lid", LID), put("place-lid", LID)],
            "assembly.part_absent",
            "look-lid",
            id="part absent",
        ),
        pytest.param(
            [put("place-tab", TAB), CLOSE_LID, look("look-tab", TAB)],
            "assembly.closed_before_install",
            "look-tab",
            id="closed before install",
        ),
        pytest.param(
            [put("place-tab", TAB, into="@nowhere")], ops.STEP_REFERENCE, "place-tab", id="step reference"
        ),
    ],
)
def test_validate_gives_each_order_rule_fixed_text_with_the_step_in_its_subject(
    steps: list[dict[str, Any]], code: str, step: str
) -> None:
    """The pin's order rules quote step ids and parts in the OrderReport; validate's message and action are fixed
    text, and the step is the subject only."""
    record = {**MAIN_ONLY, "operations": steps}
    placed, facts = placed_and_facts(record)
    [found] = [item for item in ops.validator_findings(record, placed, facts) if item.code == code]
    assert (found.severity, found.subject) == (Severity.error, step)
    assert (found.message, found.action) == ops.VALIDATE_TEXT[code]
    for value in (*(item["id"] for item in steps), HOUSING, TAB, LID, "nope", "@nowhere"):
        assert value not in found.message
        assert value not in (found.action or "")


# --------------------------------------------------------------------------- work (item: one pass per index)


def counting_claim_visits(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each visit to an entry of the sequence's claims map."""
    visits = [0]
    real: Any = sequence._claims

    class Counted(Mapping[str, Any]):
        def __init__(self, data: Mapping[str, Any]) -> None:
            self.data = data

        def __getitem__(self, key: str) -> Any:
            return self.data[key]

        def __len__(self) -> int:
            return len(self.data)

        def __iter__(self) -> Iterator[str]:
            for key in self.data:
                visits[0] += 1
                yield key

    monkeypatch.setattr(sequence, "_claims", lambda *args: Counted(real(*args)))
    return visits


def counting_step_visits(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each step visited by iterating a Build's `steps`."""
    visits = [0]

    class Steps(tuple[ops.AssemblyOperation, ...]):
        def __iter__(self) -> Iterator[ops.AssemblyOperation]:
            for item in super().__iter__():
                visits[0] += 1
                yield item

    class Counted(ops.Build):
        def __getattribute__(self, name: str) -> Any:
            value = super().__getattribute__(name)
            return Steps(value) if name == "steps" else value

    monkeypatch.setattr(sequence, "Build", Counted)
    return visits


def units(count: int, magnets: int = 2) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """`count` bench units, each a base and `magnets` magnets bonded into it, each placed into the housing."""
    record: dict[str, Any] = {
        "occurrences": [],
        "subassemblies": [{"id": "main", "title": "Main", "parts": [HOUSING]}],
        "joints": [],
    }
    steps: list[dict[str, Any]] = []
    for number in range(count):
        key, base = f"u{number}", f"TST-2{number:03d}"
        names = [f"m{number}-{index}" for index in range(magnets)]
        record["occurrences"] += [{"id": name, "PN": MAGNET} for name in names]
        record["subassemblies"].append(
            {"id": key, "title": key, "parts": [base], "occurrences": [f"@{name}" for name in names]}
        )
        steps.append({"id": f"bench-{key}", "kind": "bench", "part": base, "sub_build": key})
        steps += [{**bond(name, key), "id": f"bond-{name}", "into": base} for name in names]
        steps.append({**PLACE, "id": f"place-{key}", "part": key})
    return record, steps


@pytest.mark.parametrize("benches", [2, 4, 8])
def test_membership_visits_each_claim_once_whatever_the_number_of_builds(
    monkeypatch: pytest.MonkeyPatch, benches: int
) -> None:
    """N bench units over M claims: the members index is one pass over the claims, so the visits grow as N + M,
    never N x M."""
    record, steps = units(benches)
    placed, facts = placed_and_facts(record)
    claims = len(ops.sequence(ops.normalize({"operations": steps}), placed).claims)
    assert claims == benches * 3
    visits = counting_claim_visits(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert report.findings == ()
    assert visits[0] <= benches + claims


@pytest.mark.parametrize("benches", [2, 4, 8])
def test_repeated_benches_dont_rescan_their_build(monkeypatch: pytest.MonkeyPatch, benches: int) -> None:
    """N bench steps in one sub-build of S steps: the bench index is built with the build, so the bench rules
    visit the build's steps O(N + S) times, never N x S."""
    again = [{**BENCH, "id": f"bench-again-{number}"} for number in range(benches - 1)]
    steps = [dict(BENCH), *again, bond("mag-a"), bond("mag-b"), dict(PLACE)]
    size = len(steps) - 1  # the hanger's own steps
    visits = counting_step_visits(monkeypatch)
    report = order(steps)
    assert codes(report).count(ops.BENCH_MISPLACED) == 2 * (benches - 1)
    assert visits[0] <= benches + size


@pytest.mark.parametrize("magnets", [4, 32])
def test_repeated_installs_of_one_unit_dont_rescan_it(monkeypatch: pytest.MonkeyPatch, magnets: int) -> None:
    """One unit of a bench and M bonds installed M times, 2M + 1 steps: each install's count of the unit's
    pending steps comes from one ordered pass, so the rules visit the unit's steps O(steps) times, never M x M."""
    record, steps = units(1, magnets)
    steps += [{**steps[-1], "id": f"place-again-{number}"} for number in range(magnets - 1)]
    assert len(steps) == 2 * magnets + 1
    placed, facts = placed_and_facts(record)
    visits = counting_step_visits(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert ops.SUB_BUILD_UNFINISHED not in codes(report)
    assert visits[0] <= len(steps)


def counting_owner_comparisons(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each comparison of two build keys while the claims map is made: the sub-build keys of the steps and
    the subassembly groups become keys that count their `==`."""
    comparisons, active = [0], [False]
    real: Any = sequence._claims

    class Key(str):
        __hash__ = str.__hash__

        def __eq__(self, other: object) -> bool:
            comparisons[0] += active[0]
            return str.__eq__(self, other)

    def counted(
        resolved: list[ops.Resolved], groups: Mapping[str, list[str]], placed: Inventory | None, *extra: Any
    ) -> Any:
        keyed = [
            (op if op.sub_build is None else replace(op, sub_build=Key(op.sub_build)), *rest)
            for op, *rest in resolved
        ]
        active[0] = True
        try:
            return real(keyed, {Key(key): members for key, members in groups.items()}, placed, *extra)
        finally:
            active[0] = False

    monkeypatch.setattr(sequence, "_claims", counted)
    return comparisons


@pytest.mark.parametrize("builds", [8, 64])
def test_many_builds_claiming_one_occurrence_dont_rescan_its_owners(
    monkeypatch: pytest.MonkeyPatch, builds: int
) -> None:
    """N sub-builds each bond one magnet: each claimant joins the magnet's owners in constant time, so the owner
    comparisons grow as N, never N x N, and the owners keep their claim order."""
    bases = [f"TST-3{number:03d}" for number in range(builds)]
    record = {
        "occurrences": [{"id": "shared", "PN": MAGNET}],
        "subassemblies": [
            {"id": "main", "title": "Main", "parts": [HOUSING, *bases], "occurrences": ["@shared"]}
        ],
        "joints": [],
    }
    steps = [
        {**bond("shared", f"b{number}"), "id": f"bond-b{number}", "into": base}
        for number, base in enumerate(bases)
    ]
    placed, facts = placed_and_facts(record)
    operations = ops.normalize({"operations": steps})
    assert ops.sequence(operations, placed).claims["shared"] == tuple(
        f"b{number}" for number in range(builds)
    )
    comparisons = counting_owner_comparisons(monkeypatch)
    report = ops.check_order(operations, placed, facts)
    assert codes(report).count(ops.SUB_BUILD_SHARED) == builds - 1
    assert ops.SUB_BUILD_SHARED not in codes(report, "bond-b0")
    assert comparisons[0] <= builds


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


def joined_unit(child: str, verify: bool = True) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The hanger unit installed by a fasten whose `verify_joint` names a fixed joint of the housing and `child`."""
    joint = {
        "id": "J-001",
        "type": "fixed",
        "parent": HOUSING,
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


# --------------------------------------------------------------------------- existing equipment (FR-007, FR-008)

MOUNT = "TST-0109"  # #334's existing equipment


def existing_part(pn: str) -> Part:
    """An existing part record: a dimension range with its basis and source (FR-004)."""
    return Part.model_validate(
        {
            "PN": pn,
            "rev": "A",
            "title": "Synthetic mount",
            "material": "Steel",
            "process": "other",
            "finish": "As found",
            "mass_target": None,
            "make_buy": "existing",
            "existing": {
                "dimensions": {
                    "status": "known",
                    "value": {"lower": 18, "upper": 40, "units": "mm"},
                    "basis": "user_declared",
                    "sources": [{"kind": "user", "reference": "Mount size", "origin": "product owner"}],
                }
            },
        }
    )


def mounted(in_hanger: bool = False) -> dict[str, Any]:
    """#334 SubBuildTests' record with the existing mount in the main subassembly, or in the hanger's."""
    record = unit_record(extra=() if in_hanger else (MOUNT,))
    if in_hanger:
        record["subassemblies"][1]["parts"].append(MOUNT)
    return record


def existing_order(steps: list[dict[str, Any]], record: dict[str, Any]) -> ops.OrderReport:
    """check_order with the mount's part record, so the mount resolves as existing equipment."""
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    return ops.check_order(
        ops.normalize({"operations": steps}), placed, ops.build_facts(assembly, parts, placed)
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


FASTEN_MOUNT = {
    "id": "fasten-mount",
    "kind": "fasten",
    "part": MOUNT,
    "into": HOUSING,
    "direction": [0, 0, -1],
    "acceptance": {"kind": "torqued", "features": ["screw_head"]},
}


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


# --------------------------------------------------------------------------- installation findings in validate


def distinct_record(steps: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    """The hanger record with the existing mount in the main subassembly."""
    return {**mounted(), "operations": steps, **extra}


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


# --------------------------------------------------------------------------- work (item: unit installs move once)


def counting_moves(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each member a unit install moves in the walk, and each visit to a Build's `moved` members after it."""
    visits = [0]

    class Moves(dict[str, frozenset[str]]):
        def __setitem__(self, key: str, value: frozenset[str]) -> None:
            visits[0] += len(value)
            super().__setitem__(key, value)

    class Run(ops._Run):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.moved = Moves()

    class Moved(frozenset[str]):
        def __iter__(self) -> Iterator[str]:
            for item in super().__iter__():
                visits[0] += 1
                yield item

    class Counted(ops.Build):
        def __getattribute__(self, name: str) -> Any:
            value = super().__getattribute__(name)
            return Moved(value) if name == "moved" else value

    monkeypatch.setattr(sequence, "_Run", Run)
    monkeypatch.setattr(sequence, "Build", Counted)
    return visits


@pytest.mark.parametrize("magnets", [4, 32])
def test_repeated_installs_of_one_unit_move_its_members_once(
    monkeypatch: pytest.MonkeyPatch, magnets: int
) -> None:
    """One unit of a bench and M bonds installed M times: only its first install moves its M + 1 members, and the
    rules read them once for the receiving build's installers and once for its closures, so the work grows as M,
    never M x M. Each later install is `assembly.installed_twice`."""
    record, steps = units(1, magnets)
    steps += [{**steps[-1], "id": f"place-again-{number}"} for number in range(magnets - 1)]
    placed, facts = placed_and_facts(record)
    visits = counting_moves(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert codes(report).count("assembly.installed_twice") == magnets - 1
    assert visits[0] <= 3 * (magnets + 1)


# --------------------------------------------------------------------------- work (item: one existing view)


def counting_existing_copies(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each existing occurrence (a `mount-` id) copied into a set or a frozenset the module makes."""
    copies = [0]

    def counted(kind: Callable[..., Any]) -> Callable[..., Any]:
        def make(items: Any = ()) -> Any:
            made = kind(items)
            copies[0] += sum(1 for ref in made if isinstance(ref, str) and ref.startswith("mount-"))
            return made

        return make

    for module in (
        access,
        build_rules,
        model,
        normalize,
        order_module,
        placement,
        sequence,
        step_rules,
        validate,
    ):
        monkeypatch.setattr(module, "frozenset", counted(frozenset), raising=False)
        monkeypatch.setattr(module, "set", counted(set), raising=False)
    return copies


@pytest.mark.parametrize("size", [6, 12])
def test_existing_equipment_isnt_copied_per_step(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    """E existing occurrences and S steps over two builds: every build and step shares one view of the existing
    occurrences and keeps only its removals, so one validation copies them a fixed number of times, never E x S."""
    existing = 4
    mounts = {f"mount-{number}": f"TST-09{number:02d}" for number in range(existing)}
    record = unit_record()
    record["occurrences"] += [{"id": ident, "PN": pn} for ident, pn in mounts.items()]
    record["subassemblies"][0]["occurrences"] = [f"@{ident}" for ident in mounts]
    steps = [*unit_steps(), *(look(f"look-{number}", HOUSING) for number in range(size - 4))]
    document = {**record, "operations": steps}
    assembly = Assembly.model_validate(document)
    parts = {pn: existing_part(pn) for pn in mounts.values()}
    placed, problems = inventory(assembly, parts)
    assert not placed.refused, problems
    facts = ops.build_facts(assembly, parts, placed)
    assert set(mounts) <= facts.existing
    copies = counting_existing_copies(monkeypatch)
    assert ops.validator_findings(document, placed, facts) == []
    assert copies[0] <= existing, copies


# --------------------------------------------------------------------------- the step field rules (ADR-0017)


def test_the_step_field_rules_come_from_the_published_schema() -> None:
    """The normalizer reads the per-kind field rules and the sub-build pattern from record/assembly's schema."""
    document = schema(documents.ASSEMBLY.contract)
    assert step_fields.read(document) == step_fields.RULES
    assert step_fields.RULES.sub_build_pattern == document["$defs"]["subassembly_id"]["pattern"]
    assert ops.SUB_BUILD_ID.pattern == step_fields.RULES.sub_build_pattern
    # FR-021: a bench step requires sub_build, and allows fixture, orientation and instructions only.
    assert step_fields.RULES.only["bench"] == {
        "id",
        "kind",
        "part",
        "sub_build",
        "fixture",
        "orientation",
        "instructions",
    }
    assert step_fields.RULES.required["bench"] == ("sub_build",)
    assert {"retained_by", "fixture", "orientation", "duration", "cure"} <= set(step_fields.RULES.gated)


# --------------------------------------------------------------------------- hold (FR-025)


def cure_steps(hold: dict[str, Any]) -> list[dict[str, Any]]:
    """#334 SubBuildTests.items with a bench step first: the bonds, the hold, then the place of the hanger."""
    bench, bond_a, bond_b, place = unit_steps()
    return [bench, bond_a, bond_b, hold, place]


def test_magnets_bonded_then_cured_then_the_hanger_installed_is_clean() -> None:
    """#334 95999a32 SubBuildTests.test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean, its cure
    half: the hold is the hanger build's last bench step and passes with every other step."""
    steps = cure_steps(dict(CURE))
    report = order(steps)
    assert report.findings == ()
    assert {row["outcome"] for row in report.outcomes} == {"pass"}
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"
    placed, _ = placed_and_facts(unit_record())
    state = ops.sequence(ops.normalize({"operations": steps}), placed)
    assert [op.id for op in state.builds["hanger"].steps] == [
        "bench-hanger",
        "bond-mag-a",
        "bond-mag-b",
        "cure-hanger",
    ]


def test_the_cure_hold_sees_only_its_sub_build() -> None:
    """#334 95999a32 SubBuildTests.test_the_cure_hold_sees_only_its_sub_build. The hanger's cure hold is judged
    against the hanger build, where the hanger is in place. The same hold in the main build, before the install, sees
    the housing alone: the hanger isn't in place there, so `assembly.part_absent` fails the hold's own step. After the
    install the main build holds the hanger, and the same hold passes."""
    in_main = {key: value for key, value in CURE.items() if key != "sub_build"}
    bench, bond_a, bond_b, place = unit_steps()

    own = order([bench, bond_a, bond_b, dict(CURE), place])
    assert own.findings == ()
    assert own.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"

    early = order([bench, bond_a, bond_b, in_main, place])
    assert codes(early) == ["assembly.part_absent"]
    assert codes(early, "cure-hanger") == ["assembly.part_absent"]
    assert early.outcome("assembly.order@op:cure-hanger")["outcome"] == "fail"
    assert early.outcome("assembly.order@op:install-hanger")["outcome"] == "pass"

    late = order([bench, bond_a, bond_b, place, in_main])
    assert late.findings == ()
    assert late.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"


def test_a_cure_hold_in_the_main_build_does_not_see_a_magnet_bonded_on_the_bench() -> None:
    """The hold's part is a bench-only occurrence: the main build holds the housing alone until the hanger is
    installed, so the hold in the main build before the install is `assembly.part_absent`."""
    in_main = {key: value for key, value in CURE.items() if key != "sub_build"}
    bench, bond_a, bond_b, place = unit_steps()
    report = order([bench, bond_a, bond_b, {**in_main, "part": "@mag-a"}, place])
    assert codes(report, "cure-hanger") == ["assembly.part_absent"]


def test_a_hold_normalizes_its_own_fields() -> None:
    """FR-025: a hold reads its duration, fixture, orientation and cure; no other kind has them. It acts on its
    part in place, so it installs and removes nothing."""
    hold, bond_a = ops.normalize({"operations": [{**CURE, "orientation": [0, 0, 2]}, bond("mag-a")]}).items
    assert (hold.kind, hold.installs, hold.removes, hold.installs_unit) == ("hold", False, False, False)
    assert hold.duration == CURE["duration"]
    assert (hold.fixture, hold.orientation, hold.cure) == ("bench cure jig", (0.0, 0.0, 1.0), CURE["cure"])
    assert (bond_a.duration, bond_a.fixture, bond_a.orientation, bond_a.cure) == (None, None, None, None)
    plain = {key: value for key, value in CURE.items() if key != "cure"}
    assert ops.normalize({"operations": [plain]}).items[0].cure is None


def test_the_hold_record_is_valid_against_the_schema() -> None:
    """#334 95999a32 SubBuildTests.test_the_bench_record_is_valid_against_the_schema, its hold half, against
    record/assembly 1.2.0: "only a hold has a duration", and a hold with no duration or a cure with no time is
    refused."""
    assert violations(ASSEMBLY_OPERATION, CURE) == []
    assert violations(ASSEMBLY_OPERATION, {**bond("mag-a"), "duration": sourced(1, "h")}) != []
    assert violations(ASSEMBLY_OPERATION, {**bond("mag-a"), "cure": CURE["cure"]}) != []
    assert violations(ASSEMBLY_OPERATION, {k: v for k, v in CURE.items() if k != "duration"}) != []
    assert violations(ASSEMBLY_OPERATION, {**CURE, "cure": {"temperature": sourced(23, "deg_C")}}) != []


# --------------------------------------------------------------------------- summary of a hold (FR-025)

SUMMARY_DATASHEET = {
    "kind": "datasheet",
    "reference": "Loctite EA 9466 TDS, cure schedule",
    "url": "https://example.com/ea9466.pdf",
    "accessed": "2026-11-24",
}


def summary_of(*steps: dict[str, Any]) -> list[dict[str, Any]]:
    return ops.summary(ops.normalize({"operations": list(steps)}))


def test_a_hold_summary_row_holds_duration_fixture_orientation_and_cure() -> None:
    """Bhn-mol-592.3: a hold's row carries its duration, fixture and orientation, and its cure time and temperature,
    as the record states them. The orientation is the unit vector `normalize` reads."""
    row = summary_of({**CURE, "orientation": [0, 0, 2]})[0]
    assert row == {
        "id": "cure-hanger",
        "kind": "hold",
        "part": "TST-0102",
        "fixture": "bench cure jig",
        "orientation": [0.0, 0.0, 1.0],
        "duration": {
            "status": "known",
            "value": {"value": 24, "units": "h"},
            "basis": "supplier_typical",
            "sources": [SUMMARY_DATASHEET],
        },
        "cure": {
            "time": {
                "status": "known",
                "value": {"value": 24, "units": "h"},
                "basis": "supplier_typical",
                "sources": [SUMMARY_DATASHEET],
            },
            "temperature": {
                "status": "known",
                "value": {"value": 23, "units": "deg_C"},
                "basis": "supplier_typical",
                "sources": [SUMMARY_DATASHEET],
            },
        },
        "sub_build": "hanger",
    }


def test_a_hold_summary_row_without_cure_has_no_cure_key() -> None:
    """Bhn-mol-592.3: a hold with no cure block has no `cure` key, and an open duration shows as the record states
    it, not as a number."""
    open_duration = {"status": "unknown", "reason": "not looked up"}
    plain = {key: value for key, value in CURE.items() if key not in ("cure", "duration")}
    row = summary_of({**plain, "duration": open_duration})[0]
    assert row == {
        "id": "cure-hanger",
        "kind": "hold",
        "part": "TST-0102",
        "fixture": "bench cure jig",
        "orientation": [0.0, 0.0, 1.0],
        "duration": {"status": "unknown", "reason": "not looked up"},
        "sub_build": "hanger",
    }


def test_a_hold_summary_row_keys_follow_334() -> None:
    """Bhn-mol-592.3, R13: the hold keys are those of prototype #334's `summary` at merge 95999a32, in its order:
    `fixture` among the text fields, then `orientation`, `duration` and `cure`, then the lists."""
    row = summary_of({**CURE, "predecessors": ["bond-mag-a"]})[0]
    assert list(row) == [
        "id", "kind", "part", "fixture", "orientation", "duration", "cure", "predecessors", "sub_build"
    ]  # fmt: skip


def test_the_summary_rows_of_other_kinds_have_no_hold_keys() -> None:
    """Bhn-mol-592.3: a bench, a join and a place keep the rows they had: no `fixture`, `orientation`, `duration`
    or `cure` key."""
    rows = summary_of(dict(BENCH), bond("mag-a"), dict(PLACE))
    assert rows == [
        {"id": "bench-hanger", "kind": "bench", "part": "TST-0102", "sub_build": "hanger"},
        {
            "id": "bond-mag-a",
            "kind": "join",
            "part": "@mag-a",
            "into": "TST-0102",
            "acceptance": "flush",
            "direction": [0.0, 0.0, -1.0],
            "features": ["magnet_face", "pocket_rim"],
            "consumables": ["epoxy"],
            "sub_build": "hanger",
        },
        {
            "id": "install-hanger",
            "kind": "place",
            "part": "hanger",
            "into": "TST-0101",
            "acceptance": "engaged",
            "direction": [0.0, 0.0, -1.0],
            "features": ["hinge_pin"],
            "retained_by": {"status": "unknown", "reason": "the retaining joint isn't designed yet"},
        },
    ]


def test_a_summary_row_carries_its_sub_build_only_when_it_has_one() -> None:
    """Bhn-mol-592.11: a step of a sub-build shows its `sub_build` key, and a main-build step has none, so a guide
    consumer can tell the two apart."""
    rows = summary_of(dict(BENCH), dict(PLACE))
    assert [row.get("sub_build") for row in rows] == ["hanger", None]
    assert "sub_build" not in rows[1]


def test_a_summary_row_lists_the_retaining_step_ids_of_a_place() -> None:
    """Bhn-mol-592.11: a place's `retained_by` ids show as a list, in the record's order."""
    row = summary_of({**PLACE, "retained_by": ["screw-b", "screw-a"]})[0]
    assert row["retained_by"] == ["screw-b", "screw-a"]


def test_a_summary_row_shows_an_open_retention_fact_with_its_reason() -> None:
    """Bhn-mol-592.11: an open `retained_by` shows as the record's fact, status and reason, never as a missing key."""
    row = summary_of(dict(PLACE))[0]
    assert row["retained_by"] == {"status": "unknown", "reason": "the retaining joint isn't designed yet"}
    not_applicable = {"status": "not_applicable", "reason": "the part is captive"}
    assert summary_of({**PLACE, "retained_by": not_applicable})[0]["retained_by"] == not_applicable


def test_a_summary_row_carries_the_written_instructions() -> None:
    """Bhn-mol-592.11: a step's `instructions` show as the record's list of texts, and a step with none has no key."""
    texts = ["Wipe the pocket with isopropyl alcohol.", "Press the magnet in by hand."]
    rows = summary_of({**BENCH, "instructions": texts}, dict(PLACE))
    assert rows[0]["instructions"] == texts
    assert "instructions" not in rows[1]


def test_a_summary_tool_row_names_the_project_part_that_is_its_envelope() -> None:
    """Bhn-mol-592.11: a tool whose envelope is a project part shows `envelope_part` beside `envelope: null`; a tool
    without one has no such key."""
    step = with_tools(bond("mag-a"), {"envelope_part": TOOL_PART}, {"envelope": ENVELOPE_FILE})
    step["tool_access"][1]["tool"] = "clamp"
    first, second = summary_of(step)[0]["tools"]
    assert first == {
        "name": TOOL_NAME,
        "declared": True,
        "reach_known": False,
        "envelope": None,
        "envelope_part": TOOL_PART,
    }
    assert second == {"name": "clamp", "declared": True, "reach_known": False, "envelope": None}


SUPPLIER = [{"kind": "supplier", "reference": "email"}]
USER = [{"kind": "user", "reference": "the user", "origin": "TST"}]
OPEN_FACT = {"status": "unknown", "reason": "not looked up"}


@pytest.mark.parametrize(
    ("cure", "unsourced"),
    [
        pytest.param({"time": sourced(24, "h", SUPPLIER)}, ["time"], id="supplier time"),
        pytest.param(
            {"time": sourced(24, "h"), "temperature": OPEN_FACT}, ["temperature"], id="open temperature"
        ),
        pytest.param(
            {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C", SUPPLIER)},
            ["temperature"],
            id="supplier temperature",
        ),
        pytest.param(
            {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C", USER)},
            ["temperature"],
            id="user temperature",
        ),
        pytest.param(
            {"time": sourced(24, "h", USER), "temperature": sourced(23, "deg_C", SUPPLIER)},
            ["time", "temperature"],
            id="both",
        ),
        pytest.param({"time": sourced(24, "h"), "temperature": sourced(23, "deg_C")}, [], id="datasheet"),
        pytest.param({"time": sourced(24, "h")}, [], id="datasheet time alone"),
        pytest.param(
            {"time": sourced(24, "h", [*SUPPLIER, DATASHEET])}, [], id="datasheet among other sources"
        ),
    ],
)
def test_a_cure_figure_without_a_datasheet_source_is_unsourced(
    cure: dict[str, Any], unsourced: list[str]
) -> None:
    """#334 95999a32 SubBuildTests.test_a_cure_figure_without_a_datasheet_source_fails (its supplier time and open
    temperature) and US4 scenario 4 (FR-025): a cure time or temperature counts only as a known fact with a datasheet
    source, else one `assembly.cure_unsourced` per figure, on the hold, and the hold's order outcome fails."""
    report = order(cure_steps({**CURE, "cure": cure}))
    assert codes(report) == [ops.CURE_UNSOURCED] * len(unsourced)
    assert codes(report, "cure-hanger") == codes(report)
    assert len({item["id"] for item in report.findings}) == len(unsourced)
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == ("fail" if unsourced else "pass")
    assert [item["severity"] for item in report.findings] == ["major"] * len(unsourced)


def test_no_hold_short_for_an_unsourced_cure_time_which_is_not_compared_with_the_hold() -> None:
    """#334 95999a32 SubBuildTests.test_an_unsourced_cure_time_is_not_compared_with_the_hold: a one-hour hold of an
    unsourced 24 h cure time gives `assembly.cure_unsourced` and nothing else, no `assembly.hold_short`."""
    unsourced = {**CURE, "duration": sourced(1, "h"), "cure": {"time": sourced(24, "h", USER)}}
    assert codes(order(cure_steps(unsourced))) == [ops.CURE_UNSOURCED]


def test_findings_of_two_steps_whose_ids_slug_alike_keep_distinct_ids() -> None:
    """bhn-b120 R1-01: `cure-left` and `cure_left` slug alike, so the second step's finding takes a numeric suffix
    and no finding id repeats across the report."""
    unsourced = {"time": sourced(24, "h", USER)}
    left = {**CURE, "id": "cure-left", "cure": unsourced}
    right = {**CURE, "id": "cure_left", "cure": unsourced}
    bench, bond_a, bond_b, place = unit_steps()
    report = order([bench, bond_a, bond_b, left, right, place])
    assert [item["id"] for item in report.findings] == [
        "cure_left_cure_unsourced",
        "cure_left_cure_unsourced_2",
    ]
    assert [item["subject"] for item in report.findings] == [
        {"assembly_operation": "cure-left"},
        {"assembly_operation": "cure_left"},
    ]
    assert report.outcome("assembly.order@op:cure_left")["findings"] == ["cure_left_cure_unsourced_2"]


def test_a_hold_with_an_unresolved_part_still_gives_cure_unsourced() -> None:
    """bhn-b120 R1-02: a hold whose part names no occurrence gives `assembly.cure_unsourced` beside
    `assembly.step_reference`, not only after the reference is fixed; its order outcome fails."""
    hold = {**CURE, "part": "@nowhere", "cure": {"time": sourced(24, "h", USER)}}
    steps = cure_steps(hold)
    placed, facts = placed_and_facts(unit_record())
    report = order(steps)
    assert report.unresolved == ("cure-hanger",)
    assert codes(report) == [ops.CURE_UNSOURCED]
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "fail"
    found = ops.validator_findings({"operations": steps}, placed, facts)
    assert [(item.code, item.subject) for item in found] == [
        (ops.CURE_UNSOURCED, "cure-hanger"),
        (ops.STEP_REFERENCE, "cure-hanger"),
    ]


def test_a_hold_with_an_unresolved_part_and_a_sourced_cure_stays_unknown() -> None:
    """The unresolved hold with nothing wrong in its cure keeps its `unknown` outcome and no finding."""
    report = order(cure_steps({**CURE, "part": "@nowhere"}))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "unknown"


def test_each_hold_compares_its_duration_with_its_cure_time_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """bhn-376: one comparison gives a hold's finding and its outcome, so `_cure_order` runs once per hold."""
    seen: list[str] = []
    real = ops._cure_order

    def counting(op: Any) -> Any:
        if op.kind == "hold":
            seen.append(op.id)
        return real(op)

    monkeypatch.setattr(order_module, "_cure_order", counting)
    short = {**CURE, "duration": sourced(1, "h")}
    report = order(cure_steps(short))
    assert codes(report) == [ops.HOLD_SHORT]
    assert seen == ["cure-hanger"]
    seen.clear()
    order(cure_steps(dict(CURE)))
    assert seen == ["cure-hanger"]


def test_a_hold_row_names_each_field_it_has_and_no_other() -> None:
    """bhn-377: `_hold_row` gives orientation, duration and cure each only when present, so a hold without cure
    still shows its orientation and duration."""
    bare = ops.normalize({"operations": [{k: v for k, v in CURE.items() if k != "cure"}]}).items[0]
    assert ops._hold_row(bare) == {"orientation": [0, 0, 1], "duration": sourced(24, "h")}
    assert ops._hold_row(ops.normalize({"operations": [dict(PLACE)]}).items[0]) == {}


def test_validate_gives_cure_unsourced_at_its_hold_quoting_no_record_value() -> None:
    """FR-025 on the validate path: an error at the hold's pointer with fixed text, the hold its subject."""
    steps = cure_steps(
        {**CURE, "cure": {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C", SUPPLIER)}}
    )
    record = {**unit_record(), "operations": steps}
    placed, facts = placed_and_facts(record)
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity, found.path) == (
        ops.CURE_UNSOURCED,
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/3", "cure-hanger")
    assert "temperature" in found.message
    for value in ("cure-hanger", "23", "deg_C", "email", HANGER, "bench cure jig"):
        assert value not in found.message
        assert value not in (found.action or "")


@pytest.mark.parametrize(
    ("duration", "positive"),
    [
        pytest.param(sourced(0, "h"), False, id="zero"),
        pytest.param(sourced(-1, "h"), False, id="negative"),
        pytest.param(sourced(-48, "min"), False, id="negative minutes"),
        pytest.param(
            {**sourced(1, "h"), "value": {"lower": 0, "upper": 2, "units": "h"}}, False, id="from zero"
        ),
        pytest.param(
            {**sourced(1, "h"), "value": {"lower": -1, "upper": 2, "units": "h"}}, False, id="from <0"
        ),
        pytest.param(OPEN_FACT, False, id="open fact"),
        pytest.param({"status": "not_applicable", "reason": "no hold"}, False, id="not applicable"),
        pytest.param(sourced(1, "h"), True, id="one hour"),
        pytest.param(sourced(90, "min"), True, id="minutes"),
        pytest.param(sourced(1, "s"), True, id="one second"),
        pytest.param(
            {**sourced(1, "h"), "value": {"lower": 1, "upper": 2, "units": "h"}}, True, id="an interval"
        ),
    ],
)
def test_a_hold_that_is_not_a_positive_time_stays_unknown(duration: dict[str, Any], positive: bool) -> None:
    """#334 95999a32 SubBuildTests.test_a_hold_without_a_cure_needs_a_positive_duration (zero and negative), widened
    to a time from zero and an open fact (FR-025): such a hold's order outcome is unknown, never pass and never a
    guessed time, and no finding stands in for it."""
    plain = {key: value for key, value in CURE.items() if key != "cure"}
    report = order(cure_steps({**plain, "duration": duration}))
    row = report.outcome("assembly.order@op:cure-hanger")
    assert report.findings == ()
    assert row["outcome"] == ("pass" if positive else "unknown")
    if not positive:
        assert "not a known positive time" in row["uncertainty"]
    assert {other["outcome"] for other in report.outcomes if other is not row} == {"pass"}


def test_no_hold_short_when_a_cured_hold_has_a_non_positive_duration_it_is_unknown() -> None:
    """#334 95999a32 SubBuildTests.test_a_hold_that_is_not_a_positive_time_is_short (a -48 h hold of a 24 h cure time)
    and `_hold_doubt`: the same with or without a cure, a datasheet cure time doesn't make a zero or negative duration
    known, and main gives it `unknown` instead of `assembly.hold_short`."""
    for duration in (sourced(0, "h"), sourced(-48, "h")):
        report = order(cure_steps({**CURE, "duration": duration}))
        assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "unknown"
        assert report.findings == ()


@pytest.mark.parametrize(
    ("duration", "cure_time", "measured"),
    [
        pytest.param(
            sourced(90, "min"), sourced(1, "d"), "1.5 h, the cure time is 24 h", id="minutes and a day"
        ),
        pytest.param(
            sourced(90, "min"), sourced(2, "h"), "1.5 h, the cure time is 2 h", id="minutes and hours"
        ),
        pytest.param(
            sourced(1, "s"), sourced(24, "h"), "0.000277778 h, the cure time is 24 h", id="a second"
        ),
    ],
)
def test_hold_short_when_the_hold_is_shorter_than_the_cure_time(
    duration: dict[str, Any], cure_time: dict[str, Any], measured: str
) -> None:
    """#334 95999a32 SubBuildTests.test_a_hold_shorter_than_the_cure_time_fails (a 90 min hold of a 1 d cure time
    gives `assembly.hold_short`, `1.5 h, the cure time is 24 h`), with the hold and the cure time in different units
    (FR-025, research R9: compared through spec 005's `compare`)."""
    report = order(cure_steps({**CURE, "duration": duration, "cure": {"time": cure_time}}))
    [found] = report.findings
    assert (found["code"], found["severity"]) == ("assembly.hold_short", "major")
    assert found["subject"] == {"assembly_operation": "cure-hanger"}
    assert found["measured"]["text"] == f"the hold lasts {measured}"
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "fail"


@pytest.mark.parametrize(
    ("duration", "cure_time"),
    [
        pytest.param(sourced(1, "d"), sourced(24, "h"), id="a day for 24 hours"),
        pytest.param(sourced(25, "h"), sourced(1, "d"), id="longer than the cure"),
        pytest.param(sourced(1500, "min"), sourced(1, "d"), id="minutes for a day"),
    ],
)
def test_no_hold_short_when_the_hold_lasts_the_cure_time(
    duration: dict[str, Any], cure_time: dict[str, Any]
) -> None:
    """#334 95999a32 SubBuildTests.test_magnets_bonded_on_the_bench_then_the_hanger_installed_is_clean (a 24 h hold of
    a 24 h cure time passes), across units: a hold that lasts the cure time, however its units are stated, gives no
    `assembly.hold_short`."""
    report = order(cure_steps({**CURE, "duration": duration, "cure": {"time": cure_time}}))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"


def test_hold_short_when_a_hold_interval_overlaps_the_cure_time() -> None:
    """FR-025, spec 005 FR-056: a 20 to 30 h hold may be shorter than the 24 h cure time, and an overlap never passes
    on its own, so it gives `assembly.hold_short`; an interval wholly above the cure time is clean."""
    for lower, upper, expected in ((20, 30, ["assembly.hold_short"]), (25, 30, [])):
        duration = _interval(sourced(1, "h"), lower, upper, "h")
        report = order(cure_steps({**CURE, "duration": duration}))
        assert codes(report) == expected, (lower, upper)
    report = order(cure_steps({**CURE, "duration": _interval(sourced(1, "h"), 20, 30, "h")}))
    assert report.findings[0]["measured"]["text"] == "the hold lasts 20 to 30 h, the cure time is 24 h"


@pytest.mark.parametrize(
    "cure_time",
    [
        pytest.param(sourced(-24, "h"), id="negative"),
        pytest.param(sourced(0, "h"), id="zero"),
        pytest.param(sourced(1e308, "d"), id="overflowing"),
    ],
)
def test_no_hold_short_when_the_cure_time_cannot_be_compared_the_hold_is_unknown(
    cure_time: dict[str, Any],
) -> None:
    """#334 95999a32 SubBuildTests.test_a_cure_time_that_is_not_a_positive_time_fails_the_hold (its negative and zero
    cure time), which main reads as `unknown` instead of `assembly.hold_short` (FR-025: a time that isn't positive
    stays unknown; lead ruling 2026-12-04, bhn-6eef). A cure time whose conversion isn't finite is no ordering of
    `compare`, so it is unknown too, never a pass."""
    report = order(cure_steps({**CURE, "cure": {"time": cure_time}}))
    row = report.outcome("assembly.order@op:cure-hanger")
    assert report.findings == ()
    assert row["outcome"] == "unknown"
    assert "cure time is not a known positive time" in row["uncertainty"]


def test_no_hold_short_when_the_hold_cannot_be_converted_the_hold_is_unknown() -> None:
    """The hold's own duration is a positive time whose conversion to the canonical unit overflows: `compare` has no
    ordering, so the step is unknown with no `assembly.hold_short`, never a pass."""
    report = order(cure_steps({**CURE, "duration": sourced(1e308, "d")}))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "unknown"


def test_no_hold_short_when_compare_gives_no_ordering_the_hold_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`compare` gives UNKNOWN after both times converted (no real input reaches it: the units are listed and the
    figures positive, so it is patched): the step is unknown with no `assembly.hold_short`, never a pass, and the
    finding and the outcome read the same comparison."""
    monkeypatch.setattr(
        step_rules, "compare", lambda held, needed: Unknown("record.unit_overflow", "no ordering")
    )
    report = order(cure_steps({**CURE, "duration": sourced(90, "min"), "cure": {"time": sourced(1, "d")}}))
    row = report.outcome("assembly.order@op:cure-hanger")
    assert report.findings == ()
    assert row["outcome"] == "unknown"
    assert "cure time is not a known positive time" in row["uncertainty"]


def test_validate_gives_hold_short_at_its_hold_quoting_no_record_value() -> None:
    """FR-025 on the validate path: `assembly.hold_short` is an error at the hold's pointer with fixed text, the
    hold its subject."""
    steps = cure_steps({**CURE, "duration": sourced(90, "min"), "cure": {"time": sourced(1, "d")}})
    record = {**unit_record(), "operations": steps}
    placed, facts = placed_and_facts(record)
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity, found.path) == (
        "assembly.hold_short",
        Severity.error,
        documents.ASSEMBLY.path,
    )
    assert (found.pointer, found.subject) == ("/operations/3", "cure-hanger")
    for value in ("cure-hanger", "1.5", "24", "90", HANGER, "bench cure jig"):
        assert value not in found.message
        assert value not in (found.action or "")


def _interval(fact: dict[str, Any], lower: float, upper: float, units: str) -> dict[str, Any]:
    return {**fact, "value": {"lower": lower, "upper": upper, "units": units}}


REVERSED = [
    pytest.param(
        "duration",
        lambda: {**CURE, "duration": _interval(sourced(1, "s"), 10, 5, "s")},
        ("10", "5"),
        id="duration",
    ),
    pytest.param(
        "cure/time",
        lambda: {**CURE, "cure": {"time": _interval(sourced(1, "h"), 24, 12, "h")}},
        ("24", "12"),
        id="cure time",
    ),
    pytest.param(
        "cure/temperature",
        lambda: {
            **CURE,
            "cure": {**CURE["cure"], "temperature": _interval(sourced(1, "deg_C"), 30, 20, "deg_C")},
        },
        ("30", "20"),
        id="cure temperature",
    ),
]


@pytest.mark.parametrize(("field", "make", "bounds"), REVERSED)
def test_a_hold_figure_with_a_reversed_interval_is_refused_not_read_as_known(
    field: str, make: Any, bounds: tuple[str, str]
) -> None:
    """FR-025, quantity.tsp (lower <= upper): a reversed interval is never known, so it is refused with
    `intent.schema` naming the field and quoting no value, not read as a positive time."""
    with pytest.raises(ops.OperationsError) as refused:
        ops.normalize({"operations": [make()]})
    assert refused.value.code == "intent.schema"
    assert f"operations/0/{field}" in str(refused.value)
    assert "reversed" in str(refused.value)
    for bound in bounds:
        assert bound not in str(refused.value)


@pytest.mark.parametrize(("lower", "upper"), [(5, 10), (5, 5)])
def test_an_ordered_or_degenerate_interval_is_still_read(lower: float, upper: float) -> None:
    plain = {key: value for key, value in CURE.items() if key != "cure"}  # no cure time to be short of
    hold = {**plain, "duration": _interval(sourced(1, "s"), lower, upper, "s")}
    report = order(cure_steps(hold))
    assert report.findings == ()
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == "pass"


def _unreadable(fact: dict[str, Any], **value: Any) -> dict[str, Any]:
    return {**fact, "value": value}


UNREADABLE = [
    pytest.param(sourced(24, "mm"), id="a length"),
    pytest.param(sourced(24, "deg_C"), id="a temperature"),
    pytest.param(sourced(1, "furlong"), id="an unlisted unit"),
    pytest.param(sourced(float("inf"), "h"), id="not finite"),
    pytest.param(sourced(float("nan"), "h"), id="not a number"),
    pytest.param({**sourced(1, "h"), "value": 1}, id="a bare number"),
    pytest.param(_unreadable(sourced(1, "h"), units="h"), id="no number"),
    pytest.param(_unreadable(sourced(1, "h"), lower=1, units="h"), id="lower bound only"),
    pytest.param(_unreadable(sourced(1, "h"), upper=24, units="h"), id="upper bound only"),
    pytest.param({**sourced(1, "h"), "status": "maybe"}, id="a status of no kind"),
]


@pytest.mark.parametrize("fact", UNREADABLE)
def test_a_hold_duration_that_is_no_time_is_refused_not_left_unknown(fact: dict[str, Any]) -> None:
    """#334 95999a32 SubBuildTests.test_a_one_sided_interval_is_an_invalid_quantity_not_a_crash and
    test_the_record_reader_refuses_a_cure_or_duration_of_the_wrong_dimension, against research R9: a known duration
    that is no finite time in a listed unit (a one-bound interval, which record/common's `quantity` refuses, a
    length, an unlisted unit) isn't left `unknown`, which validate would let through: the steps are refused with
    `intent.schema` and no value in the message."""
    hold = {**CURE, "duration": fact}
    with pytest.raises(ops.OperationsError) as refused:
        ops.normalize({"operations": [hold]})
    assert refused.value.code == "intent.schema"
    assert "operations/0/duration" in str(refused.value)
    record = {**unit_record(), "operations": cure_steps(hold)}
    placed, facts = placed_and_facts(unit_record())
    [found] = ops.validator_findings(record, placed, facts)
    assert (found.code, found.severity) == ("intent.schema", Severity.error)
    assert "24" not in found.message


@pytest.mark.parametrize(
    ("figure", "fact"),
    [
        pytest.param("time", sourced(24, "mm"), id="a cure time in mm"),
        pytest.param("temperature", sourced(23, "h"), id="a cure temperature in h"),
        pytest.param("time", _unreadable(sourced(1, "h"), lower=1, units="h"), id="cure time, lower only"),
        pytest.param(
            "temperature",
            _unreadable(sourced(1, "deg_C"), upper=30, units="deg_C"),
            id="cure temperature, upper only",
        ),
    ],
)
def test_a_cure_figure_that_is_no_quantity_of_its_dimension_is_refused(
    figure: str, fact: dict[str, Any]
) -> None:
    """#334 95999a32 SubBuildTests.test_the_record_reader_refuses_a_cure_or_duration_of_the_wrong_dimension (its
    cure time in mm and cure temperature in h) and the one-sided interval case, on the cure figures (FR-025, R9).
    Whether a cure time is long enough is `assembly.hold_short`'s (`test_hold_short_when_the_hold_is_shorter_than_the_cure_time`)."""
    hold = {**CURE, "cure": {**CURE["cure"], figure: fact}}
    with pytest.raises(ops.OperationsError) as refused:
        ops.normalize({"operations": [hold]})
    assert f"operations/0/cure/{figure}" in str(refused.value)


def test_a_one_bound_interval_is_refused_by_the_schema() -> None:
    """#334 95999a32 SubBuildTests.test_a_one_sided_interval_is_an_invalid_quantity_not_a_crash, against research R9:
    record/common's `quantity` refuses an interval with one bound, on the duration and each cure figure."""
    assert violations(ASSEMBLY_OPERATION, CURE) == []
    for bound in ({"lower": 1}, {"upper": 24}):
        assert (
            violations(
                ASSEMBLY_OPERATION, {**CURE, "duration": _unreadable(sourced(1, "h"), units="h", **bound)}
            )
            != []
        ), bound
        for name in ("time", "temperature"):
            cure = {**CURE["cure"], name: _unreadable(sourced(1, "h"), units="h", **bound)}
            assert violations(ASSEMBLY_OPERATION, {**CURE, "cure": cure}) != [], (name, bound)


def test_a_schema_rule_naming_a_field_the_model_lacks_fails_closed() -> None:
    """A schema the reader can't follow refuses at import, rather than loosening the normalizer."""
    operation = {
        "properties": {"sub_build": {"pattern": "^[a-z]+$"}},
        "allOf": [
            {"if": {"properties": {"kind": {"const": "bench"}}}, "then": {"required": ["no_such_field"]}}
        ],
    }
    with pytest.raises(step_fields.StepSchemaError):
        step_fields.read({"$defs": {"assembly_operation": operation}})


# --------------------------------------------------------------------------- tool envelopes (FR-053, FR-054)

TOOL_PART = "TST-0200"  # a project part the record holds, cited as a tool's envelope
OTHER_PART = "TST-7777"  # a part number the record doesn't hold
TOOL_NAME = "zq-driver"
HANGER_AT = {"translation_mm": [10, 20, 30], "rotation": {"axis": [0, 0, 1], "angle_deg": 90}}
MAGNET_AT = {"translation_mm": [1, 2, 3]}
ENVELOPE_FILE = {"status": "unknown", "reason": "not measured"}


def envelope_record(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """The hanger subassembly turned 90 degrees about Z and moved, and `mag-a` moved inside it."""
    record = {**unit_record(placement=HANGER_AT), "operations": steps}
    record["occurrences"][0]["placement"] = MAGNET_AT
    return record


def with_tools(step: dict[str, Any], *entries: dict[str, Any]) -> dict[str, Any]:
    return {**step, "tool_access": [{"tool": TOOL_NAME, **entry} for entry in entries]}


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


# --------------------------------------------------------------------------- declared interference (FR-030)


def heat_set(part: str, into: str = HOUSING, ident: str = "heat-set") -> dict[str, Any]:
    return {
        "id": ident,
        "kind": "heat_set",
        "part": part,
        "into": into,
        "interface": "IF-001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "flush", "features": ["top_end", "boss_top_face"]},
    }


def interference(
    steps: list[dict[str, Any]], record: dict[str, Any] | None = None
) -> list[tuple[str, str, str]]:
    """The declared pairs of `steps` as (step, part, into), each occurrence by the PN or id it was placed under."""
    record = record or unit_record()
    placed, facts = placed_and_facts(record)
    found = ops.declared_interference({"operations": steps}, placed, facts)
    return [(pair.step, pair.part, pair.into) for pair in found]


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


# --------------------------------------------------------------------------- a unit's base (FR-024, bhn-gh8m)

BASE_ABSENT_TEXT = "the step installs a unit whose base occurrence isn't in place in the sub-build"
BASE_REMOVED_TEXT = (
    "the step disassembles the base of an installed unit while other parts of that unit are still on it"
)


def take_off(ident: str, part: str, build: str | None = None) -> dict[str, Any]:
    """A disassemble of `part` (by PN or `@id`) from the housing, in `build` or the main build."""
    step = {"id": ident, "kind": "disassemble", "part": part, "into": HOUSING, "direction": [0, 0, 1]}
    return step if build is None else {**step, "sub_build": build}


def validate_findings(record: dict[str, Any], steps: list[dict[str, Any]]) -> list[Finding]:
    document = {**record, "operations": steps}
    placed, facts = placed_and_facts(document)
    return ops.validator_findings(document, placed, facts)


def base_disassembled(install: dict[str, Any]) -> list[dict[str, Any]]:
    """The hanger's own steps disassemble its base, then `install` installs the unit."""
    return [dict(BENCH), bond("mag-a"), bond("mag-b"), take_off("drop-base", HANGER, "hanger"), install]


def test_declared_interference_gives_none_for_a_unit_whose_base_was_disassembled() -> None:
    """A missing base is never a silent pair: a heat_set of a unit whose own step disassembled its base declares
    none, and validate gives `assembly.sub_build_base_absent` at the installing step."""
    steps = base_disassembled(heat_set("hanger"))
    assert interference(steps) == []
    [mine] = [
        item for item in validate_findings(unit_record(), steps) if item.code == ops.SUB_BUILD_BASE_ABSENT
    ]
    assert (mine.severity, mine.subject, mine.message) == (Severity.error, "heat-set", BASE_ABSENT_TEXT)
    assert mine.pointer == "/operations/4"
    for value in ("hanger", "drop-base", HANGER, HOUSING, "mag-"):
        assert value not in mine.message
        assert value not in (mine.action or "")


def test_a_place_install_of_a_unit_whose_base_was_disassembled_gives_base_absent() -> None:
    steps = base_disassembled(dict(PLACE))
    report = order(steps)
    assert ops.SUB_BUILD_BASE_ABSENT in codes(report, "install-hanger")
    assert [item.code for item in validate_findings(unit_record(), steps)].count(
        ops.SUB_BUILD_BASE_ABSENT
    ) == 1


def test_a_repeat_install_is_installed_twice_not_a_second_base_absent() -> None:
    steps = [*base_disassembled(dict(PLACE)), {**PLACE, "id": "install-again"}]
    report = order(steps)
    assert ops.SUB_BUILD_BASE_ABSENT in codes(report, "install-hanger")
    assert codes(report, "install-again") == ["assembly.installed_twice"]


def test_an_install_with_its_base_in_place_isnt_base_absent() -> None:
    assert ops.SUB_BUILD_BASE_ABSENT not in codes(order(unit_steps()))


def test_an_existing_base_is_refused_once_by_existing_base_not_base_absent() -> None:
    """An existing occurrence is never moved, so the rule leaves it to `existing.base`: the mount, existing
    equipment, is the sub-build's bench base and the unit is then installed, and the report has one
    `existing.base` and no `assembly.sub_build_base_absent`."""
    steps = [{**BENCH, "part": MOUNT}, bond("mag-a"), bond("mag-b"), dict(PLACE)]
    report = existing_order(steps, mounted(in_hanger=True))
    assert ops.EXISTING_BASE in codes(report, "bench-hanger")
    assert codes(report).count(ops.EXISTING_BASE) == 1
    assert ops.SUB_BUILD_BASE_ABSENT not in codes(report)


def test_declared_interference_gives_none_for_a_unit_on_an_existing_base() -> None:
    """FR-007, FR-030: the reader reads the existing occurrences as validate does, so the existing mount as the
    hanger's bench base is never moved, and the unit's heat_set declares no pair against it."""
    steps = [{**BENCH, "part": MOUNT}, bond("mag-a"), bond("mag-b"), heat_set("hanger")]
    record = mounted(in_hanger=True)
    assert ops.EXISTING_BASE in codes(existing_order(steps, record), "bench-hanger")
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    facts = ops.build_facts(assembly, parts, placed)
    assert ops.declared_interference({"operations": steps}, placed, facts) == ()


def test_a_base_disassembled_under_its_installed_unit_gives_base_removed() -> None:
    steps = [*unit_steps(), take_off("drop-base", HANGER)]
    report = order(steps)
    assert codes(report, "drop-base") == [ops.SUB_BUILD_BASE_REMOVED]
    assert ops.SUB_BUILD_BASE_REMOVED not in codes(report, "install-hanger")
    [mine] = [
        item for item in validate_findings(unit_record(), steps) if item.code == ops.SUB_BUILD_BASE_REMOVED
    ]
    assert (mine.severity, mine.subject, mine.message) == (Severity.error, "drop-base", BASE_REMOVED_TEXT)
    assert mine.pointer == "/operations/4"
    for value in ("hanger", "drop-base", HANGER, HOUSING, "mag-"):
        assert value not in mine.message
        assert value not in (mine.action or "")


def test_the_base_after_the_other_moved_members_is_allowed_teardown() -> None:
    steps = [
        *unit_steps(),
        take_off("drop-a", "@mag-a"),
        take_off("drop-b", "@mag-b"),
        take_off("drop-base", HANGER),
    ]
    assert ops.SUB_BUILD_BASE_REMOVED not in codes(order(steps))


@pytest.mark.parametrize("magnets", [4, 32])
def test_base_removed_looks_each_unit_up_once_without_rescanning_steps(
    monkeypatch: pytest.MonkeyPatch, magnets: int
) -> None:
    """One unit of M magnets, then M disassembles of its base: each is one lookup of the unit by its base, so the
    rules visit a build's steps O(steps) times, never M x steps."""
    record, steps = units(1, magnets)
    base = "TST-2000"
    steps += [take_off(f"drop-{number}", base) for number in range(magnets)]
    placed, facts = placed_and_facts(record)
    visits = counting_step_visits(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert codes(report).count(ops.SUB_BUILD_BASE_REMOVED) == magnets
    assert visits[0] <= len(steps)


# ------------------------------------------------------- the same rules through the public validate (FR-024)

ARM_BASE = "LMP-0002"
ARM_INSTALL = "place_arm"
HEAT_SET_ARM: dict[str, Any] = {
    "id": ARM_INSTALL,
    "kind": "heat_set",
    "part": "arm_sub",
    "into": "LMP-0001",
    "interface": "IF-001",
    "verify_joint": "J-001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "flush", "features": ["top_end", "boss_top_face"]},
}
DROP_ARM_BASE: dict[str, Any] = {
    "id": "drop_arm_base",
    "kind": "disassemble",
    "part": ARM_BASE,
    "into": "LMP-0001",
    "direction": [0, 0, 1],
}


def install_arm_by(install: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    """Replace the arm unit's `place_arm` with `install`."""

    def change(assembly: dict[str, Any]) -> None:
        assembly["operations"] = [
            install if step["id"] == ARM_INSTALL else step for step in assembly["operations"]
        ]

    return change


def drop_arm_base(*, before_install: bool) -> Callable[[dict[str, Any]], None]:
    """Disassemble the arm unit's base in its own sub-build before the install, or in the main build after it."""

    def change(assembly: dict[str, Any]) -> None:
        step = {**DROP_ARM_BASE, "sub_build": "arm_sub"} if before_install else dict(DROP_ARM_BASE)
        steps = assembly["operations"]
        at = next(index for index, item in enumerate(steps) if item["id"] == ARM_INSTALL)
        steps.insert(at if before_install else at + 1, step)

    return change


def errors_of(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.severity is Severity.error]


def found_by_validate(root: Path, code: str) -> list[tuple[Severity, str | None, str]]:
    """Each public-validate finding of `code` as (severity, subject, message)."""
    return [(item.severity, item.subject, item.message) for item in validate(root) if item.code == code]


def arm_pairs(root: Path) -> list[tuple[str, str, str]]:
    """`declared_interference` on the record's own assembly.yaml, as (step, part, into)."""
    document = yaml.safe_load((root / documents.ASSEMBLY.path).read_text(encoding="utf-8"))
    placed, _ = inventory(Assembly.model_validate(document), {})
    return [(pair.step, pair.part, pair.into) for pair in ops.declared_interference(document, placed)]


def test_validate_gives_base_absent_and_declared_interference_none_for_a_heat_set_install(
    lamp_arm: Path,
) -> None:
    """FR-024, FR-030 through the public validate: the arm unit installed by a heat_set is clean, then the unit's
    base is disassembled first and validate gives `assembly.sub_build_base_absent` at the install, while
    `declared_interference` gives that step no pair, and still gives the record's other heat_sets theirs."""
    others = [
        ("heat_set_head_bushing", "LMP-0009", "LMP-0004"),
        ("heat_set_socket_insert", "LMP-0010", "LMP-0004"),
        ("heat_set_base_bushing", "LMP-0008", "LMP-0001"),
    ]
    us4_record(lamp_arm)
    edit(lamp_arm, "assembly.yaml", install_arm_by(HEAT_SET_ARM))
    assert errors_of(lamp_arm) == []
    assert arm_pairs(lamp_arm) == [*others, (ARM_INSTALL, ARM_BASE, "LMP-0001")]
    edit(lamp_arm, "assembly.yaml", drop_arm_base(before_install=True))
    assert found_by_validate(lamp_arm, "assembly.sub_build_base_absent") == [
        (Severity.error, ARM_INSTALL, BASE_ABSENT_TEXT)
    ]
    assert arm_pairs(lamp_arm) == others


def test_validate_gives_base_absent_for_a_place_install(lamp_arm: Path) -> None:
    """FR-024 through the public validate: the arm unit installed by a place is clean, then its base is
    disassembled first and validate gives `assembly.sub_build_base_absent` at the place."""
    us4_record(lamp_arm)
    assert errors_of(lamp_arm) == []
    edit(lamp_arm, "assembly.yaml", drop_arm_base(before_install=True))
    assert found_by_validate(lamp_arm, "assembly.sub_build_base_absent") == [
        (Severity.error, ARM_INSTALL, BASE_ABSENT_TEXT)
    ]


def test_validate_gives_base_removed_for_the_base_of_an_installed_unit_with_members_present(
    lamp_arm: Path,
) -> None:
    """FR-024 through the public validate: the arm unit is installed and clean, then its base is disassembled while
    the unit's other parts are still on it, and validate gives `assembly.sub_build_base_removed` at that step."""
    us4_record(lamp_arm)
    assert errors_of(lamp_arm) == []
    edit(lamp_arm, "assembly.yaml", drop_arm_base(before_install=False))
    assert found_by_validate(lamp_arm, "assembly.sub_build_base_removed") == [
        (Severity.error, DROP_ARM_BASE["id"], BASE_REMOVED_TEXT)
    ]


# --------------------------------------------------------------------------- place and retained_by (FR-016 to FR-019)


def tab_record(role: str | None = None) -> dict[str, Any]:
    """The housing as the main build's base, with a tab and a lid as explicit occurrences; `role` states the tab's."""
    tab: dict[str, Any] = {"id": "tab", "PN": TAB, **({"role": role} if role else {})}
    return {
        "occurrences": [tab, {"id": "lid", "PN": LID}],
        "subassemblies": [
            {"id": "main", "title": "Main", "parts": [HOUSING], "occurrences": ["@tab", "@lid"]}
        ],
        "joints": [],
    }


FASTEN_LID = {**FASTEN_MOUNT, "id": "fasten-lid", "part": "@lid"}
# The order outcome's uncertainty for a place whose cited interface has a descriptive end (FR-016).
UNKNOWN_INTERFACE_END = (
    "an end of the interface the place step cites is a description, not a part, so whether the placed part is at one "
    "of its ends is unknown"
)


def place_tab(**extra: Any) -> dict[str, Any]:
    return put("place-tab", "@tab", **extra)


def unretained(step: dict[str, Any]) -> dict[str, Any]:
    """`step` with no `retained_by`."""
    return {key: value for key, value in step.items() if key != "retained_by"}


def place_magnet(retained_by: list[str]) -> dict[str, Any]:
    """A place of magnet a onto the hanger on the bench."""
    return put("place-mag-a", "@mag-a", into=HANGER, sub_build="hanger", retained_by=retained_by)


def test_place_unretained_for_a_product_part_with_no_retained_by() -> None:
    """US2 scenario 1, FR-019: the tab resolves to product, and its place names nothing that retains it."""
    report = order([unretained(place_tab()), FASTEN_LID], tab_record())
    assert codes(report) == ["assembly.place_unretained"]
    assert codes(report, "place-tab") == ["assembly.place_unretained"]


def test_place_unretained_for_a_unit_with_no_retained_by() -> None:
    """FR-019: a place of a sub-build's unit names what retains it."""
    report = order([dict(BENCH), bond("mag-a"), bond("mag-b"), unretained(PLACE)])
    assert codes(report) == ["assembly.place_unretained"]
    assert codes(report, "install-hanger") == ["assembly.place_unretained"]


def test_a_place_retained_by_a_later_fasten_in_its_build_gives_no_finding() -> None:
    """US2 scenario 2, FR-018: the lid's fasten comes later in the main build and retains the tab."""
    report = order([place_tab(retained_by=["fasten-lid"]), FASTEN_LID], tab_record())
    assert codes(report) == []
    assert report.outcome("assembly.order@op:place-tab")["outcome"] == "pass"


@pytest.mark.parametrize(
    ("steps", "record"),
    [
        pytest.param([FASTEN_LID, place_tab(retained_by=["fasten-lid"])], tab_record(), id="an earlier step"),
        pytest.param(
            [dict(BENCH), place_magnet(["fasten-tab"]), {**FASTEN_MOUNT, "id": "fasten-tab", "part": TAB}]
            + [bond("mag-b"), dict(PLACE)],
            unit_record((TAB,)),
            id="a step of another build",
        ),
        pytest.param(
            [place_tab(retained_by=["look-tab"]), look("look-tab", "@tab"), FASTEN_LID],
            tab_record(),
            id="an inspect step",
        ),
    ],
)
def test_retained_by_not_joining_for_an_earlier_another_builds_or_an_inspect_step(
    steps: list[dict[str, Any]], record: dict[str, Any]
) -> None:
    """US2 scenario 3, FR-018: a retaining step is a joining step of the place's own build, later in record order. In
    the other-build case the main fasten comes before the hanger's install, so its build alone is at fault."""
    report = order(steps, record)
    place = next(step["id"] for step in steps if step.get("retained_by"))
    assert codes(report) == ["assembly.retained_by_not_joining"]
    assert codes(report, place) == ["assembly.retained_by_not_joining"]


def test_a_place_in_a_unit_retained_by_its_unit_before_the_install_gives_no_finding() -> None:
    """FR-018: magnet b's bond is a later joining step of the hanger sub-build, before the hanger is installed."""
    report = order([dict(BENCH), place_magnet(["bond-mag-b"]), bond("mag-b"), dict(PLACE)])
    assert codes(report) == []


def test_a_place_in_a_unit_retained_only_after_the_units_install_is_not_joining() -> None:
    """FR-018: a step in a sub-build is retained before its unit is installed. Here magnet b's bond follows the
    hanger's install, which is `assembly.sub_build_unfinished` there, and the place's retainer comes too late."""
    report = order([dict(BENCH), place_magnet(["bond-mag-b"]), dict(PLACE), bond("mag-b")])
    assert codes(report, "place-mag-a") == ["assembly.retained_by_not_joining"]
    assert codes(report, "install-hanger") == ["assembly.sub_build_unfinished"]


def test_retained_by_unknown_for_an_id_that_names_no_step() -> None:
    """US2 scenario 3, FR-018: a name that matches no step."""
    report = order([place_tab(retained_by=["no-such-step"]), FASTEN_LID], tab_record())
    assert codes(report) == ["assembly.retained_by_unknown"]
    assert codes(report, "place-tab") == ["assembly.retained_by_unknown"]


@pytest.mark.parametrize("role", ["context", "kit", "tooling"])
def test_a_placed_context_kit_or_tooling_part_needs_no_retained_by(role: str) -> None:
    """US2 scenario 4, FR-019: only a product part or a unit needs `retained_by`."""
    report = order([unretained(place_tab()), FASTEN_LID], tab_record(role))
    assert codes(report) == []
    assert report.outcome("assembly.order@op:place-tab")["outcome"] == "pass"


@pytest.mark.parametrize(
    "fact",
    [
        pytest.param({"status": "unknown", "reason": "the retaining clip isn't chosen yet"}, id="unknown"),
        pytest.param(
            {"status": "not_applicable", "reason": "gravity holds it in its pocket"}, id="not applicable"
        ),
    ],
)
def test_an_open_retained_by_fact_with_a_reason_satisfies_a_product_place_and_stays_visible(
    fact: dict[str, Any],
) -> None:
    """FR-017: an open fact with a reason satisfies FR-019, and the normalized step keeps it as the record states it."""
    step = place_tab(retained_by=fact)
    assert codes(order([step, FASTEN_LID], tab_record())) == []
    assert ops.normalize({"operations": [step]}).items[0].retained_by == fact


@pytest.mark.parametrize(
    "value",
    [
        pytest.param([], id="no id"),
        pytest.param(["fasten-lid", "fasten-lid"], id="a repeated id"),
        pytest.param("fasten-lid", id="an id, not a list"),
        pytest.param({"status": "unknown"}, id="an open fact without a reason"),
        pytest.param({"status": "known", "value": "fasten-lid"}, id="a known fact"),
    ],
)
def test_a_malformed_retained_by_is_refused_never_read_as_retained(value: Any) -> None:
    """FR-017: anything but a list of unique ids or an open fact with a reason is refused by the normalizer."""
    with pytest.raises(ops.OperationsError, match="retained_by"):
        ops.normalize({"operations": [place_tab(retained_by=value)]})


def interface_of(ident: str, from_: str, to: str, **extra: Any) -> dict[str, Any]:
    return {"id": ident, "from": from_, "to": to, "type": "mounting", "description": "Synthetic", **extra}


def interface_order(
    steps: list[dict[str, Any]], record: dict[str, Any], *interfaces: dict[str, Any]
) -> ops.OrderReport:
    """check_order with the BuildFacts validate gives, interfaces.yaml's ends among them."""
    assembly = Assembly.model_validate(record)
    placed, _ = inventory(assembly, {})
    facts = ops.build_facts(assembly, {}, placed, Interfaces.model_validate({"interfaces": list(interfaces)}))
    return ops.check_order(ops.normalize({"operations": steps}), placed, facts)


def test_place_interface_end_for_a_cited_interface_without_the_placed_part() -> None:
    """FR-016: IF-001's ends both resolve, the housing and the lid, and neither is the tab the step places."""
    steps = [place_tab(interface="IF-001", retained_by=["fasten-lid"]), FASTEN_LID]
    report = interface_order(steps, tab_record(), interface_of("IF-001", HOUSING, "@lid"))
    assert codes(report) == ["assembly.place_interface_end"]
    assert codes(report, "place-tab") == ["assembly.place_interface_end"]


def test_place_interface_unknown_for_a_cited_id_the_read_interfaces_dont_list() -> None:
    """FR-016, fail closed (bhn-0r4i4): interfaces.yaml was read and lists no IF-009, so the place that cites it
    fails at the step, never passes as a place that cites no interface."""
    steps = [place_tab(interface="IF-009", retained_by=["fasten-lid"]), FASTEN_LID]
    report = interface_order(steps, tab_record(), interface_of("IF-001", HOUSING, "@tab"))
    assert codes(report) == codes(report, "place-tab") == ["assembly.place_interface_unknown"]
    assert report.outcome("assembly.order@op:place-tab")["outcome"] == "fail"


def _set_place_arm_interface(assembly: dict[str, Any]) -> None:
    [step] = [step for step in assembly["operations"] if step["id"] == "place_arm"]
    step["interface"] = "IF-999"


def _lamp_arm_order(root: Path) -> ops.OrderReport:
    """check_order on the record at `root` with the BuildFacts validate gives, interfaces.yaml's ends among them."""
    read = read_record(root)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts)
    facts = ops.build_facts(read.assembly, read.parts, placed, read.interfaces)
    return ops.check_order(ops.normalize(as_json(read.assembly)), placed, facts)


def test_a_cited_interface_id_the_lamp_arm_doesnt_list_fails_the_places_order(lamp_arm: Path) -> None:
    """FR-016 on the migrated lamp-arm record (bhn-0r4i4): `interface: IF-999` on the otherwise valid place_arm
    turns its order row from pass to fail, with the finding at that step."""
    us4_record(lamp_arm)
    assert _lamp_arm_order(lamp_arm).outcome("assembly.order@op:place_arm")["outcome"] == "pass"
    edit(lamp_arm, "assembly.yaml", _set_place_arm_interface)
    report = _lamp_arm_order(lamp_arm)
    assert codes(report) == codes(report, "place_arm") == ["assembly.place_interface_unknown"]
    assert report.outcome("assembly.order@op:place_arm")["outcome"] == "fail"


def _set_place_arm_unresolved_receiver_and_missing_interface(assembly: dict[str, Any]) -> None:
    [step] = [step for step in assembly["operations"] if step["id"] == "place_arm"]
    step["interface"] = "IF-999"
    step["into"] = "@no-such-occurrence"


def test_a_missing_cited_interface_is_reported_beside_an_unresolved_receiver(lamp_arm: Path) -> None:
    """FR-016 on the migrated lamp-arm record (bhn-f2gqs): `interface: IF-999` with `into: '@no-such-occurrence'`
    names no single occurrence, yet the readable interfaces.yaml lists no IF-999, so the step fails with
    `assembly.place_interface_unknown` and not only `assembly.step_reference`."""
    us4_record(lamp_arm)
    edit(lamp_arm, "assembly.yaml", _set_place_arm_unresolved_receiver_and_missing_interface)
    report = _lamp_arm_order(lamp_arm)
    assert report.unresolved == ("place_arm",)
    assert codes(report) == codes(report, "place_arm") == ["assembly.place_interface_unknown"]
    assert report.outcome("assembly.order@op:place_arm")["outcome"] == "fail"
    read = read_record(lamp_arm)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts)
    facts = ops.build_facts(read.assembly, read.parts, placed, read.interfaces)
    found = ops.validator_findings(as_json(read.assembly), placed, facts)
    assert sorted((item.code, item.subject) for item in found if item.subject == "place_arm") == [
        ("assembly.place_interface_unknown", "place_arm"),
        ("assembly.step_reference", "place_arm"),
    ]


def test_interface_ends_keep_a_repeated_part_number_once_never_its_occurrences() -> None:
    """SEC-002: two hundred interfaces between the magnet PN, placed two hundred times, and the housing keep each
    part number once, so the table grows with the ends, not with interfaces times occurrences. A repeated id keeps
    its first entry, and a magnet occurrence is at a magnet end through its PN."""
    record = tab_record()
    magnets = [f"mag-{index}" for index in range(200)]
    record["occurrences"] += [{"id": ident, "PN": MAGNET} for ident in magnets]
    record["subassemblies"][0]["occurrences"] += [f"@{ident}" for ident in magnets]
    interfaces = [interface_of(f"IF-{index:03}", MAGNET, HOUSING) for index in range(200)]
    interfaces.append(interface_of("IF-000", "@tab", "@lid"))
    assembly = Assembly.model_validate(record)
    placed, _ = inventory(assembly, {})
    facts = ops.build_facts(assembly, {}, placed, Interfaces.model_validate({"interfaces": interfaces}))
    assert facts.interface_ends is not None
    ends = list(facts.interface_ends.values())
    assert len(ends) == 200
    assert {len(end.occurrences) for end in ends} == {0}
    assert {end.part_numbers for end in ends} == {frozenset((MAGNET, HOUSING))}
    first = facts.interface_ends["IF-000"]
    assert facts.at_interface_end(first, "mag-7")
    assert not facts.at_interface_end(first, "tab")


@pytest.mark.parametrize(
    "cited",
    [
        pytest.param(interface_of("IF-001", HOUSING, "@tab"), id="an occurrence end"),
        pytest.param(interface_of("IF-001", TAB, HOUSING), id="a part number end"),
        pytest.param(interface_of("IF-001", "housing", "tab", pair=["@tab", HOUSING]), id="a pair entry"),
    ],
)
def test_a_cited_interface_with_the_placed_part_at_a_resolved_end_passes(cited: dict[str, Any]) -> None:
    """FR-016: a resolved end that is the placed part is enough, beside descriptive `from` and `to`."""
    steps = [place_tab(interface="IF-001", retained_by=["fasten-lid"]), FASTEN_LID]
    report = interface_order(steps, tab_record(), cited)
    assert codes(report) == []
    assert report.outcome("assembly.order@op:place-tab")["outcome"] == "pass"


@pytest.mark.parametrize(
    "cited",
    [
        pytest.param(interface_of("IF-002", "lower_link", "upper_link"), id="lamp-arm words at both ends"),
        pytest.param(interface_of("IF-002", HOUSING, "tab_pocket"), id="a resolved end that isn't it"),
    ],
)
def test_a_cited_interface_with_a_descriptive_end_leaves_the_place_unknown(cited: dict[str, Any]) -> None:
    """FR-016, fail closed: an end that is a description may be the placed part, so the step is unknown, never
    passed, and no finding stands in for it."""
    steps = [place_tab(interface="IF-002", retained_by=["fasten-lid"]), FASTEN_LID]
    report = interface_order(steps, tab_record(), cited)
    assert codes(report) == []
    row = report.outcome("assembly.order@op:place-tab")
    assert (row["outcome"], row["uncertainty"]) == ("unknown", UNKNOWN_INTERFACE_END)


@pytest.mark.parametrize(("end", "found"), [("@mag-a", ["assembly.place_interface_end"]), (HANGER, [])])
def test_a_unit_place_compares_a_cited_interface_with_the_units_base(end: str, found: list[str]) -> None:
    """FR-016 for a unit: the placed part is the unit's base, the hanger, never one of its members."""
    report = interface_order(
        [*unit_steps()[:-1], {**PLACE, "interface": "IF-003"}],
        unit_record(),
        interface_of("IF-003", HOUSING, end),
    )
    assert codes(report) == found


def test_a_product_place_with_no_retained_by_and_no_role_facts_is_unknown_never_passed() -> None:
    """FR-019, fail closed: without the record's roles, a place with no `retained_by` may need one, so its order
    outcome is unknown with no finding."""
    report = order([unretained(place_tab()), FASTEN_LID], tab_record(), facts=False)
    assert codes(report) == []
    row = report.outcome("assembly.order@op:place-tab")
    assert (row["outcome"], row["uncertainty"]) == (
        "unknown",
        "the placed part's role isn't known, so whether the place step needs retained_by is undecided",
    )


@pytest.mark.parametrize(
    "given", [pytest.param(False, id="no facts"), pytest.param(True, id="facts without interfaces")]
)
def test_a_place_citing_an_interface_without_interface_facts_is_unknown_never_passed(given: bool) -> None:
    """FR-016, fail closed: without the record's interface ends, the cited interface may lack the placed part, so the
    place's order outcome is unknown with no finding."""
    steps = [place_tab(interface="IF-001", retained_by=["fasten-lid"]), FASTEN_LID]
    report = order(steps, tab_record(), facts=given)
    assert codes(report) == []
    row = report.outcome("assembly.order@op:place-tab")
    assert (row["outcome"], row["uncertainty"]) == (
        "unknown",
        "the record's interfaces aren't known, so whether the interface the place step cites has the placed part at "
        "one of its ends is unknown",
    )
