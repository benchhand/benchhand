# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's place with retained_by (FR-016 to FR-019)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.model import Assembly, Interfaces, as_json
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import read_record

from .assembly_steps_support import (
    BENCH,
    FASTEN_MOUNT,
    HANGER,
    HOUSING,
    LID,
    MAGNET,
    PLACE,
    TAB,
    bond,
    codes,
    look,
    order,
    placed_and_facts,
    put,
    unit_record,
    unit_steps,
)
from .test_record_validate import edit, us4_record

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


def test_retained_part_absent_for_a_retainer_that_comes_once_the_part_is_removed() -> None:
    """FR-018: the tab is placed, taken off again, and only then is the lid fastened that retains it. The fasten holds
    nothing of the tab, so the place fails; fastened before the tab comes off, it passes."""
    pull = {"id": "pull-tab", "kind": "disassemble", "part": "@tab", "into": HOUSING, "direction": [0, 0, 1]}
    removed = order([place_tab(retained_by=["fasten-lid"]), pull, FASTEN_LID], tab_record())
    assert codes(removed, "place-tab") == ["assembly.retained_part_absent"]
    held = order([place_tab(retained_by=["fasten-lid"]), FASTEN_LID, pull], tab_record())
    assert held.outcome("assembly.order@op:place-tab")["outcome"] == "pass"


def test_a_retainer_after_the_part_is_removed_holds_no_earlier_placement() -> None:
    """FR-018 and FR-020: the tab is placed, taken off and placed again before the lid is fastened. The fasten holds
    the second placement only: the first fails and gives the fasten no coverage, whether or not the tab is put back."""
    pull = {"id": "pull-tab", "kind": "disassemble", "part": "@tab", "into": HOUSING, "direction": [0, 0, 1]}
    again = place_tab(id="place-tab-again", retained_by=["fasten-lid"])
    steps = [place_tab(retained_by=["fasten-lid"]), pull, again, FASTEN_LID]
    report = order(steps, tab_record())
    assert codes(report, "place-tab") == ["assembly.retained_part_absent"]
    assert report.outcome("assembly.order@op:place-tab-again")["outcome"] == "pass"
    placed, facts = placed_and_facts(tab_record())
    held = ops.placements({"operations": steps}, placed, facts)
    assert (held["place-tab"].retainers, held["place-tab-again"].retainers) == ((), ("fasten-lid",))
    removed = ops.placements({"operations": steps[:2] + steps[3:]}, placed, facts)
    assert removed["place-tab"].retainers == ()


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
