# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_order`` save check over ``[[operation]]`` steps in TOML (design-v8.7 §14, M4.9; ADR-0021).

Each test runs the checks through ``check_project``, the path a save takes. The lamp cases read ``lamp-fdm-steps``
and ``lamp-fdm-steps-raw`` [C-56]. The rest write a small project of the parts TST-0101 to TST-0105, placed once
each, and port the order cases of ``record/test_assembly_order.py`` (cad-motion's ``blocked_socket.yaml`` steps,
its corpus mutants and their twins, the never-installed cases) and ``record/test_step_state_budget.py``, plus the
bench and hold cases of ``record/test_assembly_steps*.py`` that judge order. Those record tests keep guarding the
rules themselves; these guard that the TOML project reaches them, one result per step and one for the product."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pygit2
import pytest
import tomlkit
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_core.project.checks.order import PRODUCT
from benchhand_core.project.checks.run import check_project
from benchhand_core.record.rules.assembly import MAX_STEPS
from benchhand_core.record.rules.steps import access
from benchhand_core.record.rules.steps import sequence as walk
from benchhand_core.record.rules.steps.build_rules import UNKNOWN_INTERFACE_END
from repo_support import CHECKOUT

from ..save_support import World, saved, world
from .support import edit, findings

FIXTURES = CHECKOUT / "tests" / "fixtures"

FLOW = '[save]\nchecks = ["schema", "references", "assembly_lint", "assembly_operations", "assembly_order"]\n'
PARTS = {
    "housing": "TST-0101",
    "bearing": "TST-0102",
    "cover": "TST-0103",
    "screw": "TST-0104",
    "bracket": "TST-0105",
}
SEAT = {
    "id": "seat-bearing",
    "kind": "press_fit",
    "part": "TST-0102",
    "into": "TST-0101",
    "interface": "IF-001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["outer_face", "seat_floor"]},
}
COVER = {
    "id": "fit-cover",
    "kind": "close",
    "part": "TST-0103",
    "into": "TST-0101",
    "closes": ["TST-0102"],
    "direction": [0, 0, -1],
}
BRACKET = {
    "id": "mount-bracket",
    "kind": "join",
    "part": "TST-0105",
    "into": "TST-0101",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "standoff", "features": ["bracket_foot", "housing_top"]},
}
SCREW = {
    "id": "fasten-cover",
    "kind": "fasten",
    "part": "TST-0104",
    "into": "TST-0103",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["head_face", "cover_top"]},
}
PULL = {
    "id": "pull-bearing",
    "kind": "disassemble",
    "part": "TST-0102",
    "into": "TST-0101",
    "direction": [0, 0, 1],
}
VALID = [SEAT, COVER, SCREW, BRACKET]
"""blocked_socket.yaml's steps in the order its order half passes, the screw driven before the bracket blocks it."""
JOINT = {"axis": [0, 0, 1], "origin": [0, 0, 0], "nominal": 0, "range": [0, 0]}


def project(
    tmp_path: Path,
    steps: list[dict[str, Any]] | None,
    layout: dict[str, Any] | None = None,
    *,
    existing: tuple[str, ...] = (),
    flow: str = FLOW,
) -> Path:
    """A project of ``steps`` (none: no ``operation`` key) over ``layout``'s ``occurrences``, by default each part of
    ``PARTS`` placed once at the top, and its other assembly ``tables``, with a part.toml per part number they place
    and ``existing`` the existing ones, and its ``interfaces`` text as interfaces.toml."""
    root = tmp_path / "order"
    layout = layout or {}
    placed = layout.get("occurrences") or {ident: {"pn": pn} for ident, pn in PARTS.items()}
    tables = layout.get("tables")
    for pn in sorted({entry["pn"] for entry in placed.values() if "pn" in entry}):
        part = root / "parts" / pn / "part.toml"
        part.parent.mkdir(parents=True)
        supply = "existing" if pn in existing else "buy"
        part.write_text(f'title = "{pn}"\nsupply = "{supply}"\n', encoding="utf-8")
    document: dict[str, Any] = {"occurrence": placed, **(tables or {})}
    if steps is not None:
        document["operation"] = steps
    (root / "assembly.toml").write_text(tomlkit.dumps(document), encoding="utf-8")
    (root / "flow.toml").write_text(flow, encoding="utf-8")
    if "interfaces" in layout:
        (root / "interfaces.toml").write_text(layout["interfaces"], encoding="utf-8")
    return root


def order(root: Path) -> dict[str, CheckResult]:
    """The ``assembly_order`` results of the project at ``root``, by subject, in the order the check gives them."""
    return {each.subject: each for each in check_project(root) if each.check == "assembly_order"}


def statuses(root: Path) -> dict[str, str]:
    return {subject: each.status.value for subject, each in order(root).items()}


def codes(result: CheckResult) -> list[str]:
    return [code for _, code, _ in findings(result)]


def steps(*items: dict[str, Any]) -> list[dict[str, Any]]:
    return copy.deepcopy(list(items))


# --------------------------------------------------------------------------- the lamp [C-56]


def test_lamp_fdm_full_orders_its_head_as_a_bench_unit_and_passes_all_but_the_open_retainer() -> None:
    """Bead bhn-i1lhf: the head's bushing and insert are heat-set in arm_sub's sub-build, before the unit is placed
    onto the upper link, so the bushing never goes in behind the clevis cheek. The order rules accept it as they do
    lamp-fdm-steps': only place_head's open retained_by is unknown."""
    results = [each for each in check_project(FIXTURES / "lamp-fdm-full") if each.check == "assembly_order"]
    assert [(each.subject, each.status.value) for each in results] == [
        ("heat_set_base_bushing", "pass"),
        ("bench_head", "pass"),
        ("heat_set_head_bushing", "pass"),
        ("heat_set_socket_insert", "pass"),
        ("place_head", "unknown"),
        (PRODUCT, "pass"),
    ]


def test_lamp_fdm_steps_passes_its_product_and_leaves_its_open_retainer_unknown() -> None:
    """Each step gets one result and the product one more. place_head's retained_by is an open fact: it completes
    the field (FR-017), but no step is known to hold the head, so the place can't pass, and its reason is the
    fact's own."""
    results = [each for each in check_project(FIXTURES / "lamp-fdm-steps") if each.check == "assembly_order"]
    assert [(each.subject, each.status.value) for each in results] == [
        ("heat_set_base_bushing", "pass"),
        ("place_head", "unknown"),
        ("heat_set_head_bushing", "pass"),
        ("heat_set_socket_insert", "pass"),
        (PRODUCT, "pass"),
    ]
    [found] = (results[1].report or {})["findings"]
    assert (found["code"], found["message"]) == (
        "order.undecided",
        "place_head's retained_by is an open fact, so no step is known to hold the placed part: the head pin and "
        "rings that hold the head on the upper link aren't in lamp-fdm",
    )


def _stored(lamp: World, version_commit: str) -> dict[tuple[str, str], dict[str, Any]]:
    """The check results the version commit stores, by check and subject."""
    repo = pygit2.Repository(str(lamp.root))
    tree = repo[version_commit].peel(pygit2.Tree)
    stored = repo[tree[".benchhand/version/checks.json"].id].peel(pygit2.Blob)
    return {(each["check"], each["subject"]): each for each in json.loads(stored.data)}


def test_a_named_save_whose_interface_end_isnt_a_string_records_it_and_still_publishes(
    tmp_path: Path,
) -> None:
    """PR-justified: ADR-0032 §9, a representable schema failure still saves; a crash here aborts every named save
    of a project with such an interface end, so it must not merge. As #1094 holds it for the operations: IF-006's
    end b names the head in a list. The end names nothing, so whether place_head's interface has the head at an end
    is unknown, and the version is published with ``schema: fail``, never an exception."""
    lamp = world(tmp_path, source=FIXTURES / "lamp-fdm-steps")
    edit(lamp.folder, "interfaces.toml", 'b = { occ = "head",', 'b = { occ = ["head"],')

    version = saved(lamp.save())
    stored = _stored(lamp, str(version.version_commit))
    assert stored[("schema", "project")]["status"] == "fail"
    place = stored[("assembly_order", "place_head")]
    assert (place["status"], stored[("assembly_order", PRODUCT)]["status"]) == ("unknown", "pass")
    messages = [each["message"] for each in place["report"]["findings"]]
    assert any(UNKNOWN_INTERFACE_END in message for message in messages), messages


def test_lamp_fdm_steps_raw_fails_the_product_naming_lmp_0004_and_passes_its_steps() -> None:
    results = order(FIXTURES / "lamp-fdm-steps-raw")
    product = results.pop(PRODUCT)
    assert {each.status.value for each in results.values()} == {"pass"}
    assert (product.status.value, product.reason) == ("fail", "assembly.never_installed")
    [found] = (product.report or {})["findings"]
    assert (found["subject"], found["pointer"]) == ("LMP-0004", "/occurrence/head")
    assert found["message"].endswith("(LMP-0004)")


def test_lamp_fdm_without_steps_gets_no_assembly_order() -> None:
    assert order(FIXTURES / "lamp-fdm") == {}


# --------------------------------------------------------------------------- order and closure


def test_a_valid_order_passes_every_step_and_the_product(tmp_path: Path) -> None:
    """record TestOrder test_a_valid_order_passes_with_its_limited_scope."""
    assert statuses(project(tmp_path, steps(*VALID))) == {
        "seat-bearing": "pass",
        "fit-cover": "pass",
        "fasten-cover": "pass",
        "mount-bracket": "pass",
        PRODUCT: "pass",
    }


def test_a_predecessor_that_names_a_later_step_fails_its_step(tmp_path: Path) -> None:
    """record TestOrder test_a_receiving_part_installed_later_and_a_late_predecessor_fail, its second half."""
    items = steps(*VALID)
    items[0]["predecessors"] = ["fit-cover"]
    results = order(project(tmp_path, items))
    assert findings(results["seat-bearing"]) == [("fail", "assembly.order_impossible", "seat-bearing")]
    assert [subject for subject, each in results.items() if each.status.value != "pass"] == ["seat-bearing"]


def test_a_predecessor_that_names_no_step_fails_its_step(tmp_path: Path) -> None:
    items = steps(*VALID)
    items[0]["predecessors"] = ["no-such-step"]
    assert codes(order(project(tmp_path, items))["seat-bearing"]) == ["assembly.predecessor_unknown"]


def _reordered(*ids: str) -> list[dict[str, Any]]:
    by_id = {each["id"]: each for each in (SEAT, COVER, SCREW, BRACKET)}
    return steps(*(by_id[ident] for ident in ids))


def _with(items: list[dict[str, Any]], *more: dict[str, Any]) -> list[dict[str, Any]]:
    return [*items, *copy.deepcopy(list(more))]


def _twice() -> list[dict[str, Any]]:
    items = steps(*VALID)
    items.insert(1, {**copy.deepcopy(SEAT), "id": "seat-bearing-again"})
    return items


MUTANTS = [
    ("closed_before_install", _reordered("fit-cover", "seat-bearing", "mount-bracket", "fasten-cover"), "seat-bearing", "assembly.closed_before_install"),
    ("receiving_part_later", _reordered("seat-bearing", "fasten-cover", "fit-cover", "mount-bracket"), "fasten-cover", "assembly.into_absent"),
    ("enclosed_part_removed", _with(steps(*VALID), PULL), "pull-bearing", "assembly.closed_before_install"),
    ("part_never_installed", steps(SEAT, COVER, SCREW), PRODUCT, "assembly.never_installed"),
    ("part_installed_twice", _twice(), "seat-bearing-again", "assembly.installed_twice"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("items", "subject", "code"), [each[1:] for each in MUTANTS], ids=[each[0] for each in MUTANTS]
)
def test_each_corpus_mutant_fails_its_result_where_its_twin_passes(
    tmp_path: Path, items: list[dict[str, Any]], subject: str, code: str
) -> None:
    """record test_each_corpus_mutant_fails_the_order_and_its_twin_passes (assembly_operations_order.py:72); the
    twin is ``VALID``, which test_a_valid_order_passes_every_step_and_the_product passes."""
    result = order(project(tmp_path, items))[subject]
    assert (result.status.value, result.reason) == ("fail", code)


def test_a_step_on_a_part_not_yet_in_place_fails_part_absent(tmp_path: Path) -> None:
    """record TestOrder test_a_step_on_a_part_not_in_place_and_a_closure_over_a_removed_part_fail."""
    tune = {
        "id": "tune-bracket",
        "kind": "adjust",
        "part": "TST-0105",
        "acceptance": {"kind": "adjusted", "features": ["bracket_foot"]},
    }
    results = order(project(tmp_path, steps(tune, *VALID)))
    assert findings(results["tune-bracket"]) == [("fail", "assembly.part_absent", "tune-bracket")]
    assert results["fit-cover"].status.value == "pass"


def test_a_reference_that_names_no_one_occurrence_leaves_its_step_undecided(tmp_path: Path) -> None:
    """record TestOrder test_an_unresolved_reference_keeps_its_step_unknown_and_lists_what_it_could_name: a part
    number placed twice."""
    placed = {"housing": {"pn": "TST-0101"}, "left": {"pn": "TST-0102"}, "right": {"pn": "TST-0102"}}
    result = order(project(tmp_path, steps(SEAT), {"occurrences": placed}))["seat-bearing"]
    [found] = (result.report or {})["findings"]
    assert (result.status.value, found["code"]) == ("unknown", "order.undecided")
    assert (
        found["message"]
        == "seat-bearing: TST-0102 is ambiguous: it is placed 2 times; name one of @left, @right"
    )


def test_a_joining_step_that_closes_a_part_blocks_a_later_step_that_reaches_it(tmp_path: Path) -> None:
    """``closes`` on a joining step encloses what it names, as a close's does (assembly.tsp ``closes``): once the
    bracket closes the cover, the screw driven into the cover can't reach it. The steps before stay valid."""
    items = _reordered("seat-bearing", "fit-cover", "mount-bracket", "fasten-cover")
    items[2]["closes"] = ["TST-0103"]
    results = order(project(tmp_path, items))
    assert {subject: each.status.value for subject, each in results.items() if subject != PRODUCT} == {
        "seat-bearing": "pass",
        "fit-cover": "pass",
        "mount-bracket": "pass",
        "fasten-cover": "fail",
    }
    assert codes(results["fasten-cover"]) == ["assembly.closed_before_install"]


def test_a_close_into_a_receiver_a_joining_step_enclosed_fails(tmp_path: Path) -> None:
    """No later step reaches a part a step's ``closes`` lists (assembly.tsp ``closes``), its receiver included: once
    the seated bearing closes the housing, the cover can't be closed into it. Its twin, the housing left open, passes
    the cover."""
    placed = {"occurrences": {ident: {"pn": PARTS[ident]} for ident in ("housing", "bearing", "cover")}}
    closed = order(project(tmp_path / "closed", steps({**SEAT, "closes": ["TST-0101"]}, COVER), placed))
    assert findings(closed["fit-cover"]) == [("fail", "assembly.closed_before_install", "fit-cover")]
    assert closed["seat-bearing"].status.value == "pass"
    open_ = order(project(tmp_path / "open", steps(SEAT, COVER), placed))
    assert open_["fit-cover"].status.value == "pass"


def test_a_joining_step_that_closes_a_part_not_in_place_fails(tmp_path: Path) -> None:
    """The enclosed part must be in place, whichever kind encloses it: the cover is fitted, then taken off, and the
    bracket then claims to close it."""
    pull = {**PULL, "id": "pull-cover", "part": "TST-0103"}
    items = steps(SEAT, COVER, pull, {**BRACKET, "closes": ["TST-0103"]})
    results = order(project(tmp_path, items))
    assert findings(results["mount-bracket"]) == [("fail", "assembly.part_absent", "mount-bracket")]


THREE = {"occurrences": {ident: {"pn": PARTS[ident]} for ident in ("housing", "bearing", "bracket")}}
PLACE = {
    "id": "place-bearing",
    "kind": "place",
    "part": "TST-0102",
    "into": "TST-0101",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "engaged", "features": ["outer_face"]},
    "retained_by": ["mount-bracket"],
}


def test_a_place_whose_retainer_comes_once_the_part_is_removed_fails(tmp_path: Path) -> None:
    """The bearing is placed, pulled out, and only then is its named retainer joined: the retainer holds nothing.
    Its twin, with the bracket joined before the bearing is pulled, passes the place."""
    removed = order(project(tmp_path / "removed", steps(PLACE, PULL, BRACKET), THREE))["place-bearing"]
    assert findings(removed) == [("fail", "assembly.retained_part_absent", "place-bearing")]
    held = order(project(tmp_path / "held", steps(PLACE, BRACKET, PULL), THREE))["place-bearing"]
    assert held.status.value == "pass"


def test_a_retainer_holds_only_the_placement_that_survives_until_it(tmp_path: Path) -> None:
    """The bearing is placed, pulled and placed again, then the bracket both places name is joined: it holds the
    second placement only, so the first fails though the bearing is back in place by then."""
    again = {**PLACE, "id": "place-bearing-again"}
    results = order(project(tmp_path, steps(PLACE, PULL, again, BRACKET), THREE))
    assert findings(results["place-bearing"]) == [("fail", "assembly.retained_part_absent", "place-bearing")]
    assert results["place-bearing-again"].status.value == "pass"


def test_a_place_whose_interface_ends_both_name_another_part_fails(tmp_path: Path) -> None:
    """Both ends of IF-002 name the housing, at two features, so both resolve and neither is the bearing: the
    interface describes another pair, a definite failure, not an unknown."""
    interfaces = (
        '[IF-002]\nkind = "fit"\na = { occ = "TST-0101", feature = "bore" }\n'
        'b = { occ = "TST-0101", feature = "face" }\nclearance_mm = 0.2\n'
    )
    items = steps({**PLACE, "interface": "IF-002"}, BRACKET)
    result = order(project(tmp_path, items, {**THREE, "interfaces": interfaces}))["place-bearing"]
    assert findings(result) == [("fail", "assembly.place_interface_end", "place-bearing")]


def test_a_late_predecessor_fails_its_step_though_its_part_is_ambiguous(tmp_path: Path) -> None:
    """A known failure stays one [C-09]: the predecessor rule needs only the step ids and their order, so the
    ambiguous bearing doesn't turn seat-bearing's late predecessor into an unknown."""
    placed = {"housing": {"pn": "TST-0101"}, "left": {"pn": "TST-0102"}, "right": {"pn": "TST-0102"}}
    items = steps(
        {**SEAT, "predecessors": ["look"]}, {**LOOK, "part": "@left", "predecessors": ["seat-bearing"]}
    )
    result = order(project(tmp_path, items, {"occurrences": placed}))["seat-bearing"]
    assert (result.status.value, result.reason) == ("fail", "assembly.order_impossible")


# --------------------------------------------------------------------------- bases and builds


def test_the_product_fails_each_occurrence_no_step_installs_besides_the_base(tmp_path: Path) -> None:
    """record TestNeverInstalled test_an_occurrence_no_operation_names_fails_the_product_order and
    test_each_missing_installer_is_named: one finding per floating occurrence, in occurrence id order."""
    product = order(project(tmp_path, steps(SEAT)))[PRODUCT]
    assert findings(product) == [
        ("fail", "assembly.never_installed", "TST-0105"),
        ("fail", "assembly.never_installed", "TST-0103"),
        ("fail", "assembly.never_installed", "TST-0104"),
    ]


def test_an_empty_sequence_over_two_parts_leaves_one_floating_and_over_one_is_its_base(
    tmp_path: Path,
) -> None:
    """record TestNeverInstalled test_an_empty_known_sequence_over_two_parts_leaves_one_floating and
    test_an_empty_known_sequence_over_one_part_is_its_base."""
    two = {"housing": {"pn": "TST-0101"}, "bearing": {"pn": "TST-0102"}}
    assert findings(order(project(tmp_path / "two", [], {"occurrences": two}))[PRODUCT]) == [
        ("fail", "assembly.never_installed", "TST-0102")
    ]
    one = {"housing": {"pn": "TST-0101"}}
    assert statuses(project(tmp_path / "one", [], {"occurrences": one})) == {PRODUCT: "pass"}


def test_a_listed_check_over_an_assembly_with_no_steps_leaves_the_product_undecided(tmp_path: Path) -> None:
    """record TestOrder test_unknown_operations_stay_unknown."""
    results = order(project(tmp_path, None))
    assert [(subject, codes(each)) for subject, each in results.items()] == [(PRODUCT, ["order.undecided"])]


def test_an_existing_part_is_never_chosen_as_the_base(tmp_path: Path) -> None:
    """The step names the existing TST-0101 first, so the base is the next occurrence, TST-0103, and TST-0105 and
    TST-0104 float beside it, in id order."""
    placed = {ident: {"pn": pn} for ident, pn in PARTS.items()}
    product = order(project(tmp_path, steps(SEAT), {"occurrences": placed}, existing=("TST-0101",)))[PRODUCT]
    messages = [each["message"] for each in (product.report or {})["findings"]]
    assert [each["subject"] for each in (product.report or {})["findings"]] == ["TST-0105", "TST-0104"]
    assert all("(the base is @cover)" in message for message in messages)


UNIT = {
    "occurrences": {
        "housing": {"pn": "TST-0101"},
        "carrier": {"pn": "TST-0103", "parent": "unit"},
        "bearing": {"pn": "TST-0102", "parent": "unit"},
    },
    "tables": {
        "subassembly": {"unit": {"title": "Bearing unit"}},
        "joint": {"j-1": {"type": "fixed", "parent": "housing", "child": "carrier", **JOINT}},
    },
}
BENCH = {"id": "bench-unit", "kind": "bench", "part": "TST-0103", "sub_build": "unit"}
SEAT_IN_UNIT = {**SEAT, "into": "TST-0103", "sub_build": "unit"}
MOUNT_UNIT = {**BRACKET, "id": "mount-unit", "part": "unit", "verify_joint": "j-1"}
LOOK = {
    "id": "look",
    "kind": "inspect",
    "part": "TST-0102",
    "acceptance": {"kind": "inspected", "features": ["face"]},
}


def test_the_steps_of_a_bench_unit_are_judged_in_its_sub_build(tmp_path: Path) -> None:
    """The bearing is in place in the unit's sub-build once seated, and in the main build only once the unit is
    mounted: a main-build inspect of it passes after the mount and fails part_absent before it."""
    after = project(tmp_path / "after", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT, LOOK), UNIT)
    assert set(statuses(after).values()) == {"pass"}
    before = order(project(tmp_path / "before", steps(BENCH, SEAT_IN_UNIT, LOOK, MOUNT_UNIT), UNIT))
    assert findings(before["look"]) == [("fail", "assembly.part_absent", "look")]
    assert before["seat-bearing"].status.value == "pass"


def test_a_unit_installed_before_its_own_steps_are_done_fails(tmp_path: Path) -> None:
    """bhn-93boq: the bearing is seated in the unit's sub-build only after the mount carried the unit into the
    main build, so the product never holds it: the product names it, and not the carrier the mount carried."""
    results = order(project(tmp_path, steps(BENCH, MOUNT_UNIT, SEAT_IN_UNIT), UNIT))
    assert codes(results["mount-unit"]) == ["assembly.sub_build_unfinished"]
    assert findings(results[PRODUCT]) == [("fail", "assembly.never_installed", "TST-0102")]


def test_a_unit_joined_through_a_joint_whose_child_names_no_occurrence_fails(tmp_path: Path) -> None:
    """j-1's child names no instance, so the joint mount-unit verifies has no part end: a definite failure, as the
    TOML's references check has no joint backstop. The fixture as it stands, the child the unit's base, passes."""
    dangling = copy.deepcopy(UNIT)
    dangling["tables"]["joint"]["j-1"]["child"] = "missing-carrier"
    results = order(project(tmp_path / "dangling", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), dangling))
    assert findings(results["mount-unit"]) == [("fail", "assembly.sub_build_joint_end", "mount-unit")]
    twin = order(project(tmp_path / "twin", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), UNIT))
    assert twin["mount-unit"].status.value == "pass"


def test_a_unit_joined_through_a_joint_whose_parent_names_no_occurrence_fails(tmp_path: Path) -> None:
    """A joint is between two instance paths (assembly.tsp ``ProjectJoint``): j-1's child is the unit's base, but
    its parent names no instance, so the joint mount-unit verifies joins nothing known, a definite failure. The
    fixture as it stands passes, in test_a_unit_joined_through_a_joint_whose_child_names_no_occurrence_fails."""
    dangling = copy.deepcopy(UNIT)
    dangling["tables"]["joint"]["j-1"]["parent"] = "missing-housing"
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), dangling))
    assert findings(results["mount-unit"]) == [("fail", "assembly.sub_build_joint_end", "mount-unit")]


def test_a_unit_joined_through_a_joint_whose_parent_is_another_member_of_the_unit_fails(
    tmp_path: Path,
) -> None:
    """j-1's child is the unit's base, but its parent, the bearing, is another member of the same unit: the joint
    holds nothing to the receiver, so mount-unit fails. The fixture as it stands, the parent the housing, passes."""
    inside = copy.deepcopy(UNIT)
    inside["tables"]["joint"]["j-1"]["parent"] = "bearing"
    results = order(project(tmp_path / "inside", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), inside))
    assert findings(results["mount-unit"]) == [("fail", "assembly.sub_build_joint_end", "mount-unit")]
    twin = order(project(tmp_path / "twin", steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), UNIT))
    assert twin["mount-unit"].status.value == "pass"


PLACED_UNIT = copy.deepcopy(UNIT)
PLACED_UNIT["occurrences"]["unit-a"] = {"sub": "unit"}
PLACED_UNIT["tables"]["joint"]["j-1"]["child"] = "unit-a/carrier"
"""UNIT placed once, by the occurrence unit-a, so its members' instance paths run through it."""


@pytest.mark.parametrize("part", ["unit@unit-a", "unit"])
def test_a_unit_named_by_its_one_placement_is_judged_as_the_bare_unit(tmp_path: Path, part: str) -> None:
    """unit@unit-a names the one placement of unit, so the order rules install the unit it places, as they do for
    the bare unit: every step and the product pass."""
    mount = {**MOUNT_UNIT, "part": part}
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, mount), PLACED_UNIT))
    assert {subject: each.status.value for subject, each in results.items()} == {
        "bench-unit": "pass",
        "seat-bearing": "pass",
        "mount-unit": "pass",
        PRODUCT: "pass",
    }


@pytest.mark.parametrize("part", ["unit@housing", "unit@nowhere"])
def test_a_unit_named_by_no_placement_of_it_installs_nothing_in_the_order(tmp_path: Path, part: str) -> None:
    """housing places a part, not unit, and nowhere is no occurrence, so the reference keeps its text, names no
    occurrence, and the step is undecided, never a pass (assembly_operations fails it)."""
    mount = {**MOUNT_UNIT, "part": part}
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, mount), PLACED_UNIT))
    assert (results["mount-unit"].status.value, codes(results["mount-unit"])) == (
        "unknown",
        ["order.undecided"],
    )


TWO_UNITS = copy.deepcopy(PLACED_UNIT)
TWO_UNITS["occurrences"]["unit-b"] = {"sub": "unit", "at": [100, 0, 0]}
TWO_UNITS["tables"]["joint"]["j-2"] = {
    "type": "fixed",
    "parent": "housing",
    "child": "unit-b/carrier",
    **JOINT,
}
"""PLACED_UNIT placed twice at the top, by unit-a and unit-b, with j-2 joining unit-b's carrier to the housing."""
MOUNT_A = {**MOUNT_UNIT, "id": "mount-a", "part": "unit@unit-a"}
MOUNT_B = {**MOUNT_UNIT, "id": "mount-b", "part": "unit@unit-b", "verify_joint": "j-2"}


def saved_checks(root: Path) -> dict[str, list[CheckResult]]:
    """Every result of the project at ``root``, by check."""
    found: dict[str, list[CheckResult]] = {}
    for each in check_project(root):
        found.setdefault(each.check, []).append(each)
    return found


def test_each_placement_of_a_unit_placed_twice_is_installed_and_judged_in_its_own_build(
    tmp_path: Path,
) -> None:
    """bhn-la0f7: unit@unit-a and unit@unit-b each install one instance of unit, each through the joint whose child
    is that instance's carrier, so every step, the product and assembly_operations pass: the unit's steps are walked
    once per installed instance."""
    root = project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_A, MOUNT_B), TWO_UNITS)
    results = saved_checks(root)
    assert {each.subject: each.status.value for each in results["assembly_order"]} == {
        "bench-unit": "pass",
        "seat-bearing": "pass",
        "mount-a": "pass",
        "mount-b": "pass",
        PRODUCT: "pass",
    }
    assert [each.status.value for each in results["assembly_operations"]] == ["pass"]


def test_a_placement_installed_twice_fails_and_leaves_the_other_instance_never_installed(
    tmp_path: Path,
) -> None:
    """bhn-la0f7: both mounts name unit@unit-a, so the second installs that instance again, and unit-b's carrier and
    bearing are never put in place: the product names each, pointing at its occurrence."""
    again = {**MOUNT_A, "id": "mount-again"}
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_A, again), TWO_UNITS))
    assert findings(results["mount-again"]) == [("fail", "assembly.installed_twice", "mount-again")]
    assert results["mount-a"].status.value == "pass"
    product = results[PRODUCT]
    assert findings(product) == [
        ("fail", "assembly.never_installed", "TST-0102"),
        ("fail", "assembly.never_installed", "TST-0103"),
    ]
    found = (product.report or {})["findings"]
    assert [each["pointer"] for each in found] == ["/occurrence/bearing", "/occurrence/carrier"]
    assert all("@unit-b/" in each["message"] for each in found)


def test_a_placement_installed_through_another_instances_joint_fails(tmp_path: Path) -> None:
    """bhn-la0f7: mount-b installs unit@unit-b but verifies j-1, whose child is unit-a's carrier, not the base of
    the instance it installs."""
    wrong = {**MOUNT_B, "verify_joint": "j-1"}
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_A, wrong), TWO_UNITS))
    assert findings(results["mount-b"]) == [("fail", "assembly.sub_build_joint_end", "mount-b")]
    assert results["mount-a"].status.value == "pass"


def test_a_placement_installed_into_an_enclosed_receiver_fails(tmp_path: Path) -> None:
    """bhn-la0f7: once mount-a closes the housing, unit@unit-b can't be installed into it; its twin, the housing
    left open, passes."""
    closing = {**MOUNT_A, "closes": ["TST-0101"]}
    closed = order(project(tmp_path / "closed", steps(BENCH, SEAT_IN_UNIT, closing, MOUNT_B), TWO_UNITS))
    assert findings(closed["mount-b"]) == [("fail", "assembly.closed_before_install", "mount-b")]
    assert closed["mount-a"].status.value == "pass"
    open_ = order(project(tmp_path / "open", steps(BENCH, SEAT_IN_UNIT, MOUNT_A, MOUNT_B), TWO_UNITS))
    assert open_["mount-b"].status.value == "pass"


def test_the_placement_no_step_installs_is_never_the_main_builds_base(tmp_path: Path) -> None:
    """bhn-la0f7: the housing is existing and the unit holds only its carrier, so once mount-a installs unit-a,
    unit-b's carrier is the one occurrence no build holds: it is never in place in the main build, so never its
    implicit base, and the product fails naming it."""
    lone = copy.deepcopy(TWO_UNITS)
    del lone["occurrences"]["bearing"]
    results = order(project(tmp_path, steps(BENCH, MOUNT_A), lone, existing=("TST-0101",)))
    assert results["mount-a"].status.value == "pass"
    product = results[PRODUCT]
    assert findings(product) == [("fail", "assembly.never_installed", "TST-0103")]
    [found] = (product.report or {})["findings"]
    assert "@unit-b/carrier" in found["message"]


def test_a_unit_install_naming_an_internal_build_key_installs_nothing(tmp_path: Path) -> None:
    """bhn-la0f7: the walk keys each walked placement's build apart, but never by a name a step authors, so a
    typo'd unit-0 names no build: it fails in both checks, moves no unit, and both real mounts pass."""
    typo = {**MOUNT_A, "id": "mount-typo", "part": "unit-0"}
    results = saved_checks(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, typo, MOUNT_A, MOUNT_B), TWO_UNITS))
    ordered = {each.subject: each for each in results["assembly_order"]}
    assert findings(ordered["mount-typo"]) == [("fail", "assembly.sub_build_unknown", "mount-typo")]
    assert (ordered["mount-a"].status.value, ordered["mount-b"].status.value) == ("pass", "pass")
    [operations] = results["assembly_operations"]
    assert operations.status.value == "fail"
    assert any(subject == "mount-typo" for _, _, subject in findings(operations))


def test_a_bare_unit_placed_twice_installs_no_instance(tmp_path: Path) -> None:
    """The bare unit names neither placement: the step is undecided, says why, and installs nothing, so neither
    instance is in place."""
    bare = {**MOUNT_A, "part": "unit"}
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, bare), TWO_UNITS))
    [found] = (results["mount-a"].report or {})["findings"]
    assert (results["mount-a"].status.value, found["code"]) == ("unknown", "order.undecided")
    assert (
        found["message"] == "mount-a names the unit unit, which its build holds 2 times: name one placement"
    )


def test_a_bare_unit_and_its_one_placement_install_it_twice(tmp_path: Path) -> None:
    """unit is placed once, so unit and unit@unit-a name the same instance: the second install is a duplicate."""
    alias = {**MOUNT_UNIT, "id": "mount-again", "part": "unit@unit-a"}
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT, alias), PLACED_UNIT))
    assert findings(results["mount-again"]) == [("fail", "assembly.installed_twice", "mount-again")]
    assert results["mount-unit"].status.value == "pass"


FRAMED = copy.deepcopy(PLACED_UNIT)
FRAMED["occurrences"]["frame-a"] = {"sub": "frame"}
FRAMED["occurrences"]["unit-a"] = {"sub": "unit", "parent": "frame"}
FRAMED["tables"]["subassembly"]["frame"] = {"title": "Frame"}
FRAMED["tables"]["joint"]["j-1"]["child"] = "frame-a/unit-a/carrier"
"""PLACED_UNIT with unit-a inside frame, which frame-a places: the placement sits in frame's build, not the top's."""


def test_a_top_level_step_gets_no_credit_for_a_placement_in_another_build(tmp_path: Path) -> None:
    """bhn-la0f7: unit@unit-a names a placement inside frame, so a top-level step installs no instance by it:
    assembly_operations fails it and the order leaves it undecided, never a pass."""
    mount = {**MOUNT_UNIT, "part": "unit@unit-a"}
    results = saved_checks(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, mount), FRAMED))
    [operations] = results["assembly_operations"]
    assert ("fail", "operation.reference_unknown", "mount-unit") in findings(operations)
    [mounted] = [each for each in results["assembly_order"] if each.subject == "mount-unit"]
    assert (mounted.status.value, codes(mounted)) == ("unknown", ["order.undecided"])


def test_a_top_level_bare_unit_placed_only_inside_another_build_installs_nothing(tmp_path: Path) -> None:
    """bhn-93boq: unit is placed once, by unit-a inside frame, so the bare unit names no instance of the main
    build's: assembly_operations fails it and the order leaves the step undecided and says why, never a pass, as
    for unit@unit-a. The unit is built on the bench but never reaches the product: a later main-build inspect of the
    bearing fails part_absent, and the product names the carrier and the bearing it never holds."""
    later = {**LOOK, "predecessors": ["mount-unit"]}
    results = saved_checks(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT, later), FRAMED))
    [operations] = results["assembly_operations"]
    assert ("fail", "operation.reference_unknown", "mount-unit") in findings(operations)
    ordered = {each.subject: each for each in results["assembly_order"]}
    mounted = ordered["mount-unit"]
    [found] = (mounted.report or {})["findings"]
    assert (mounted.status.value, found["code"]) == ("unknown", "order.undecided")
    assert found["message"] == (
        "mount-unit names the unit unit, which its build holds no instance of: it sits in another build"
    )
    assert findings(ordered["look"]) == [("fail", "assembly.part_absent", "look")]
    assert findings(ordered[PRODUCT]) == [
        ("fail", "assembly.never_installed", "TST-0102"),
        ("fail", "assembly.never_installed", "TST-0103"),
    ]


NESTED = copy.deepcopy(FRAMED)
NESTED["occurrences"]["plate"] = {"pn": "TST-0104", "parent": "frame"}
NESTED["tables"]["joint"]["j-1"]["parent"] = "frame-a/plate"
NESTED["tables"]["joint"]["j-2"] = {"type": "fixed", "parent": "housing", "child": "frame-a/plate", **JOINT}
"""FRAMED with a plate in frame, which unit's carrier is joined to (j-1), and the plate joined to the housing (j-2)."""
BENCH_FRAME = {"id": "bench-frame", "kind": "bench", "part": "TST-0104", "sub_build": "frame"}
UNIT_INTO_FRAME = {**MOUNT_UNIT, "into": "TST-0104", "sub_build": "frame"}
MOUNT_FRAME = {**BRACKET, "id": "mount-frame", "part": "frame", "verify_joint": "j-2"}


def test_a_unit_installed_into_a_build_that_never_reaches_the_product_is_never_installed(
    tmp_path: Path,
) -> None:
    """bhn-93boq: the unit is mounted into frame's build, but no step installs frame, so neither the plate nor the
    unit's carrier and bearing reach the product; its twin, frame mounted at the top, carries all three there. The
    mount into an open sub-build fails sub_build_nested in both (FR-023): the product judges where the parts go."""
    unit_steps = (BENCH, SEAT_IN_UNIT, BENCH_FRAME, UNIT_INTO_FRAME)
    stranded = order(project(tmp_path / "stranded", steps(*unit_steps), NESTED))
    assert findings(stranded[PRODUCT]) == [
        ("fail", "assembly.never_installed", "TST-0102"),
        ("fail", "assembly.never_installed", "TST-0103"),
        ("fail", "assembly.never_installed", "TST-0104"),
    ]
    twin = order(project(tmp_path / "twin", steps(*unit_steps, MOUNT_FRAME), NESTED))
    assert codes(twin["mount-unit"]) == ["assembly.sub_build_nested"]
    assert (twin["mount-frame"].status.value, twin[PRODUCT].status.value) == ("pass", "pass")


def _split_out(root: Path, *keys: str) -> None:
    """Move the occurrences ``keys`` out of assembly.toml into assembly/more.toml."""
    main = tomlkit.parse((root / "assembly.toml").read_text(encoding="utf-8"))
    moved = {key: main["occurrence"].pop(key) for key in keys}  # type: ignore[union-attr]
    (root / "assembly.toml").write_text(tomlkit.dumps(main), encoding="utf-8")
    (root / "assembly").mkdir()
    (root / "assembly" / "more.toml").write_text(tomlkit.dumps({"occurrence": moved}), encoding="utf-8")


def _places(result: CheckResult) -> list[tuple[str | None, str, str | None]]:
    """The (subject, file, pointer) of each finding of a result."""
    return [
        (each.get("subject"), each["path"], each.get("pointer")) for each in (result.report or {})["findings"]
    ]


def test_a_never_installed_occurrence_points_at_the_file_that_holds_it(tmp_path: Path) -> None:
    """bhn-xj18b: cover and screw sit in assembly/more.toml, the bracket in assembly.toml; no step installs any of
    them, and each finding names its occurrence's own file."""
    root = project(tmp_path, steps(SEAT))
    _split_out(root, "cover", "screw")
    assert _places(order(root)[PRODUCT]) == [
        ("TST-0105", "assembly.toml", "/occurrence/bracket"),
        ("TST-0103", "assembly/more.toml", "/occurrence/cover"),
        ("TST-0104", "assembly/more.toml", "/occurrence/screw"),
    ]


def test_a_part_stranded_in_a_sub_build_points_at_the_file_that_holds_it(tmp_path: Path) -> None:
    """bhn-xj18b: the plate in frame's build, held by assembly/more.toml, never reaches the product; the unit's
    carrier and bearing, held by assembly.toml, never do either."""
    root = project(tmp_path, steps(BENCH, SEAT_IN_UNIT, BENCH_FRAME, UNIT_INTO_FRAME), NESTED)
    _split_out(root, "plate")
    assert _places(order(root)[PRODUCT]) == [
        ("TST-0102", "assembly.toml", "/occurrence/bearing"),
        ("TST-0103", "assembly.toml", "/occurrence/carrier"),
        ("TST-0104", "assembly/more.toml", "/occurrence/plate"),
    ]


def test_a_child_mounted_after_its_parent_never_reaches_the_product(tmp_path: Path) -> None:
    """bhn-93boq: frame is mounted at the top before the unit is mounted into frame's build, so frame's install
    carries only its plate: the unit's carrier and bearing land in frame's build after it has left, and never reach
    the product. mount-frame fails sub_build_unfinished, a later inspect of the bearing fails part_absent, and the
    product names the carrier and the bearing it never holds, never a pass."""
    results = order(
        project(tmp_path, steps(BENCH, SEAT_IN_UNIT, BENCH_FRAME, MOUNT_FRAME, UNIT_INTO_FRAME, LOOK), NESTED)
    )
    assert "assembly.sub_build_unfinished" in codes(results["mount-frame"])
    assert "assembly.part_absent" in codes(results["look"])
    assert findings(results[PRODUCT]) == [
        ("fail", "assembly.never_installed", "TST-0102"),
        ("fail", "assembly.never_installed", "TST-0103"),
    ]


def test_a_bare_unit_placed_in_the_main_build_beside_a_frame_still_installs(tmp_path: Path) -> None:
    """The twin of the case above: unit is placed at the top, so the bare unit is one instance of the main build's
    and every step passes."""
    results = order(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), PLACED_UNIT))
    assert results["mount-unit"].status.value == "pass"


def test_a_join_whose_part_names_no_occurrence_retains_nothing(tmp_path: Path) -> None:
    """bhn-la0f7: the bracket's join names unit@nowhere, so what it joins isn't known: it stays undecided, and the
    place it would retain is undecided too, never credited."""
    unresolved = {**BRACKET, "part": "unit@nowhere"}
    results = order(project(tmp_path, steps(PLACE, unresolved), THREE))
    assert codes(results["mount-bracket"]) == ["order.undecided"]
    [found] = (results["place-bearing"].report or {})["findings"]
    assert (results["place-bearing"].status.value, found["code"]) == ("unknown", "order.undecided")


def test_a_join_whose_part_names_no_occurrence_encloses_nothing(tmp_path: Path) -> None:
    """bhn-la0f7: the unresolved join's closes would enclose the housing, but it moves and encloses nothing, so the
    bracket after it reaches the housing and passes."""
    unresolved = {**BRACKET, "id": "join-nowhere", "part": "unit@nowhere", "closes": ["TST-0101"]}
    results = order(project(tmp_path, steps(PLACE, unresolved, BRACKET), THREE))
    assert codes(results["join-nowhere"]) == ["order.undecided"]
    assert results["mount-bracket"].status.value == "pass"


def test_a_hold_whose_duration_is_open_leaves_its_step_undecided(tmp_path: Path) -> None:
    """record test_assembly_steps_holds: a hold whose duration isn't a known positive time stays unknown (FR-025)."""
    hold = {
        "id": "hold-bearing",
        "kind": "hold",
        "part": "TST-0102",
        "duration": {"status": "unknown", "reason": "the adhesive isn't chosen"},
        "fixture": "bench jig",
        "orientation": [0, 0, 1],
    }
    results = order(project(tmp_path, steps(SEAT, hold, *VALID[1:])))
    assert findings(results["hold-bearing"]) == [("unknown", "order.undecided", "hold-bearing")]
    assert results[PRODUCT].status.value == "pass"


# --------------------------------------------------------------------------- access


def test_a_step_with_tool_access_is_judged_for_its_order_alone(tmp_path: Path) -> None:
    """Retires the test that a step with ``tool_access`` is ``unknown`` on a save (bhn-bn3w.9.21). A save once left such
    a step ``unknown`` with a code that said no check established the tool's reach, for no geometric access check ran on
    a save. A tool's reach is no fact the record holds, so the save judges the step's order only, and the build's
    ``assembly.tool_reach`` judges its reach from the kernel (``kernel/test_build_reach.py``). A plain ``tools`` name
    stays display text."""
    items = steps(*VALID)
    items[2]["tool_access"] = [{"tool": "3 mm hex socket on a ratchet", "approach": [0, 0, -1]}]
    items[3]["tools"] = ["torque driver"]
    results = order(project(tmp_path, items))
    assert {key: each.status.value for key, each in results.items()} == {
        "seat-bearing": "pass",
        "fit-cover": "pass",
        "fasten-cover": "pass",
        "mount-bracket": "pass",
        PRODUCT: "pass",
    }
    assert [each.report for each in results.values()] == [None] * 5


# --------------------------------------------------------------------------- never a pass on what isn't judged


def test_a_step_that_breaks_its_kinds_rules_leaves_every_result_unknown(tmp_path: Path) -> None:
    items = steps(*VALID)
    del items[0]["into"]
    results = order(project(tmp_path, items))
    assert {subject: codes(each) for subject, each in results.items()} == {
        subject: ["order.steps_unread"] for subject in (*(each["id"] for each in VALID), PRODUCT)
    }


def test_a_step_named_product_gets_its_own_result_beside_the_products(tmp_path: Path) -> None:
    """``product`` is a valid step id, and the product's subject is ``PRODUCT``, which no step id can be: each keeps
    its own result, and the step is judged."""
    items = steps(*VALID)
    items[0]["id"] = "product"
    assert statuses(project(tmp_path, items)) == {
        "product": "pass",
        "fit-cover": "pass",
        "fasten-cover": "pass",
        "mount-bracket": "pass",
        PRODUCT: "pass",
    }


def test_a_step_whose_id_the_schema_refuses_as_product_takes_its_place_as_its_subject(tmp_path: Path) -> None:
    """An id is lower case, so ``PRODUCT`` breaks the schema; the step still keeps a result of its own, named by its
    file and index, and the product's is apart from it."""
    items = steps(*VALID)
    items[0]["id"] = PRODUCT
    results = order(project(tmp_path, items))
    assert list(results) == [
        "assembly.toml/operation/0",
        "fit-cover",
        "fasten-cover",
        "mount-bracket",
        PRODUCT,
    ]
    assert {code for each in results.values() for code in codes(each)} == {"order.input_invalid"}


TWICE = {
    "occurrences": {
        "housing": {"pn": "TST-0101"},
        "bearing": {"pn": "TST-0102", "parent": "unit"},
        "left": {"sub": "unit"},
        "right": {"sub": "unit"},
    },
    "tables": {"subassembly": {"unit": {"title": "Bearing unit"}}},
}


def test_a_subassembly_placed_twice_is_walked_once_per_instance(tmp_path: Path) -> None:
    """Each bearing is its own instance: a top-level step that names TST-0102 names two and is undecided, and no
    step installs either, so the product names both."""
    results = order(project(tmp_path, steps(SEAT), TWICE))
    assert {subject: codes(each) for subject, each in results.items()} == {
        "seat-bearing": ["order.undecided"],
        PRODUCT: ["assembly.never_installed", "assembly.never_installed"],
    }


def test_a_late_predecessor_fails_its_step_though_a_subassembly_is_placed_twice(tmp_path: Path) -> None:
    """A known failure stays one [C-09]: two looks at the housing, the first naming the second as its predecessor,
    beside a twice-placed unit whose bearings no step installs."""
    first = {**LOOK, "id": "look-housing", "part": "TST-0101", "predecessors": ["look-again"]}
    again = {**LOOK, "id": "look-again", "part": "TST-0101"}
    results = order(project(tmp_path, steps(first, again), TWICE))
    assert {subject: codes(each) for subject, each in results.items()} == {
        "look-housing": ["assembly.order_impossible"],
        "look-again": [],
        PRODUCT: ["assembly.never_installed", "assembly.never_installed"],
    }


@pytest.mark.parametrize("ident", ["fit-cover", None], ids=["repeated-id", "unparsed"])
def test_an_assembly_that_isnt_one_document_gives_the_product_alone_unknown(
    tmp_path: Path, ident: str | None
) -> None:
    """A step id that repeats is the loader's refusal, as a file that doesn't parse is."""
    items = steps(*VALID)
    items[0]["id"] = ident or items[0]["id"]
    root = project(tmp_path, items)
    if ident is None:
        (root / "assembly.toml").write_text("[[operation]\n", encoding="utf-8")
    assert {subject: codes(each) for subject, each in order(root).items()} == {
        PRODUCT: ["order.input_invalid"]
    }


def test_an_assembly_whose_part_record_doesnt_load_is_not_judged(tmp_path: Path) -> None:
    unloaded = project(tmp_path, steps(*VALID))
    (unloaded / "parts" / "TST-0105" / "part.toml").write_text('title = "TST-0105"\n', encoding="utf-8")
    assert {code for each in order(unloaded).values() for code in codes(each)} == {"order.input_invalid"}


def test_a_walk_past_its_state_bound_leaves_every_result_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """record test_step_state_budget test_a_record_at_the_caps_whose_states_would_pass_the_bound_is_refused_before_
    they_are_made, with the bound lowered so a small project passes it: no result is credited."""
    monkeypatch.setattr(walk, "MAX_STEP_STATE", 2)
    results = order(project(tmp_path, steps(*VALID)))
    assert {code for each in results.values() for code in codes(each)} == {"assembly.too_large"}
    assert len(results) == len(VALID) + 1


def _inspections(count: int) -> list[dict[str, Any]]:
    """``count`` inspections of the housing, each its own id, none naming a tool: each leaves the build unchanged."""
    return [{**LOOK, "id": f"look-{number}", "part": "TST-0101"} for number in range(count)]


ONE = {"occurrences": {"housing": {"pn": "TST-0101"}}}


def test_steps_past_the_admission_check_leave_every_result_unknown(tmp_path: Path) -> None:
    """record test_assembly_budget: FR-055's fixed bound of 2,000 steps is checked before any step is read, so one
    more unchanged inspection than the bound credits none."""
    results = order(project(tmp_path, _inspections(MAX_STEPS + 1), ONE))
    assert len(results) == MAX_STEPS + 2
    assert {code for each in results.values() for code in codes(each)} == {"assembly.too_large"}
    [found] = (results[PRODUCT].report or {})["findings"]
    assert found["message"] == (
        "the order isn't judged: the assembly files hold 2,001 steps, past the fixed bound of 2,000, so no step is read"
    )


def test_steps_at_the_bound_with_no_tool_make_no_access_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At the bound every unchanged inspection passes, and the save makes no per-step obstacle sets: no step
    declares a tool, so no access request is made at all."""
    made: list[str] = []

    class Counted(access.AccessRequest):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self.operation.id)

    monkeypatch.setattr(access, "AccessRequest", Counted)
    results = order(project(tmp_path, _inspections(MAX_STEPS), ONE))
    assert (len(results), {each.status.value for each in results.values()}) == (MAX_STEPS + 1, {"pass"})
    assert made == []


def test_unchanged_steps_share_one_state_so_an_assembly_past_one_state_per_step_still_passes(
    tmp_path: Path,
) -> None:
    """record test_step_state_budget test_steps_that_change_nothing_share_their_state_so_a_record_at_the_caps_keeps_
    it_bounded: a thousand rings joined to the housing one step each, then an inspection per step left. Once they are
    in place one snapshot of the build fits the walk's state bound and one per inspection would pass it. A step that
    changes nothing shares the snapshot before it, so every step passes rather than the walk stopping with
    ``assembly.too_large``."""
    rings = 1_000
    layout = {
        "occurrences": {
            "housing": {"pn": "TST-0101"},
            **{f"ring-{number}": {"pn": "TST-0104"} for number in range(rings)},
        }
    }
    joins = [{**BRACKET, "id": f"join-{number}", "part": f"@ring-{number}"} for number in range(rings)]
    looks = _inspections(MAX_STEPS - rings)
    assert rings * rings // 2 < walk.MAX_STEP_STATE < len(looks) * (rings + 1)
    results = order(project(tmp_path, joins + looks, layout))
    assert (len(results), {each.status.value for each in results.values()}) == (MAX_STEPS + 1, {"pass"})


def test_an_older_save_list_still_gets_assembly_order_but_never_credited(tmp_path: Path) -> None:
    flow = '[save]\nchecks = ["schema", "references", "assembly_lint", "assembly_operations"]\n'
    results = order(project(tmp_path, steps(*VALID), flow=flow))
    assert {subject: codes(each) for subject, each in results.items()} == {
        subject: ["check.excluded"] for subject in (*(each["id"] for each in VALID), PRODUCT)
    }
    assert {each.status.value for each in results.values()} == {"unknown"}
