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
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_core.project.checks.run import check_project
from benchhand_core.record.rules.steps import sequence as walk

from .support import findings

FIXTURES = Path(__file__).resolve().parents[5] / "tests" / "fixtures"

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
    and ``existing`` the existing ones."""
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


def test_lamp_fdm_steps_gives_each_step_one_passing_result_and_the_product_one_more() -> None:
    results = [each for each in check_project(FIXTURES / "lamp-fdm-steps") if each.check == "assembly_order"]
    assert [(each.subject, each.status.value) for each in results] == [
        ("heat_set_base_bushing", "pass"),
        ("place_head", "pass"),
        ("heat_set_head_bushing", "pass"),
        ("heat_set_socket_insert", "pass"),
        ("product", "pass"),
    ]


def test_lamp_fdm_steps_raw_fails_the_product_naming_lmp_0004_and_passes_its_steps() -> None:
    results = order(FIXTURES / "lamp-fdm-steps-raw")
    product = results.pop("product")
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
        "product": "pass",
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
    ("part_never_installed", steps(SEAT, COVER, SCREW), "product", "assembly.never_installed"),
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


# --------------------------------------------------------------------------- bases and builds


def test_the_product_fails_each_occurrence_no_step_installs_besides_the_base(tmp_path: Path) -> None:
    """record TestNeverInstalled test_an_occurrence_no_operation_names_fails_the_product_order and
    test_each_missing_installer_is_named: one finding per floating occurrence, in occurrence id order."""
    product = order(project(tmp_path, steps(SEAT)))["product"]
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
    assert findings(order(project(tmp_path / "two", [], {"occurrences": two}))["product"]) == [
        ("fail", "assembly.never_installed", "TST-0102")
    ]
    one = {"housing": {"pn": "TST-0101"}}
    assert statuses(project(tmp_path / "one", [], {"occurrences": one})) == {"product": "pass"}


def test_a_listed_check_over_an_assembly_with_no_steps_leaves_the_product_undecided(tmp_path: Path) -> None:
    """record TestOrder test_unknown_operations_stay_unknown."""
    results = order(project(tmp_path, None))
    assert [(subject, codes(each)) for subject, each in results.items()] == [("product", ["order.undecided"])]


def test_an_existing_part_is_never_chosen_as_the_base(tmp_path: Path) -> None:
    """The step names the existing TST-0101 first, so the base is the next occurrence, TST-0103, and TST-0105 and
    TST-0104 float beside it, in id order."""
    placed = {ident: {"pn": pn} for ident, pn in PARTS.items()}
    product = order(project(tmp_path, steps(SEAT), {"occurrences": placed}, existing=("TST-0101",)))[
        "product"
    ]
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
    root = project(tmp_path, steps(BENCH, MOUNT_UNIT, SEAT_IN_UNIT), UNIT)
    assert codes(order(root)["mount-unit"]) == ["assembly.sub_build_unfinished"]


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
    assert results["product"].status.value == "pass"


# --------------------------------------------------------------------------- access


def test_a_step_with_tool_access_is_unknown_with_reach_unknown(tmp_path: Path) -> None:
    """record TestOrder test_the_access_plan_lists_obstacles_and_keeps_a_named_tool_unknown: a tool's reach is no
    fact, so the step that names one in tool_access can't pass, while a plain tools name is display text."""
    items = steps(*VALID)
    items[2]["tool_access"] = [{"tool": "3 mm hex socket on a ratchet", "approach": [0, 0, -1]}]
    items[3]["tools"] = ["torque driver"]
    results = order(project(tmp_path, items))
    [found] = (results["fasten-cover"].report or {})["findings"]
    assert (results["fasten-cover"].status.value, found["code"]) == ("unknown", "access.reach_unknown")
    assert found["message"].startswith(
        "fasten-cover needs 3 mm hex socket on a ratchet to reach it past 3 occurrence(s) in place"
    )
    assert (results["mount-bracket"].status.value, results["product"].status.value) == ("pass", "pass")


# --------------------------------------------------------------------------- never a pass on what isn't judged


def test_a_step_that_breaks_its_kinds_rules_leaves_every_result_unknown(tmp_path: Path) -> None:
    items = steps(*VALID)
    del items[0]["into"]
    results = order(project(tmp_path, items))
    assert {subject: codes(each) for subject, each in results.items()} == {
        subject: ["order.steps_unread"] for subject in (*(each["id"] for each in VALID), "product")
    }


def test_a_step_named_product_leaves_every_result_unknown(tmp_path: Path) -> None:
    """Its result would share the product's subject, so the two are one result, and it is unknown."""
    items = steps(*VALID)
    items[0]["id"] = "product"
    results = order(project(tmp_path, items))
    assert list(results) == ["product", "fit-cover", "fasten-cover", "mount-bracket"]
    assert {code for each in results.values() for code in codes(each)} == {"order.steps_unread"}


def test_a_subassembly_placed_twice_leaves_every_result_unknown(tmp_path: Path) -> None:
    placed = {
        "housing": {"pn": "TST-0101"},
        "bearing": {"pn": "TST-0102", "parent": "unit"},
        "left": {"sub": "unit"},
        "right": {"sub": "unit"},
    }
    tables = {"subassembly": {"unit": {"title": "Bearing unit"}}}
    results = order(project(tmp_path, steps(SEAT), {"occurrences": placed, "tables": tables}))
    assert {subject: codes(each) for subject, each in results.items()} == {
        "seat-bearing": ["order.instances_repeated"],
        "product": ["order.instances_repeated"],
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
        "product": ["order.input_invalid"]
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


def test_an_older_save_list_still_gets_assembly_order_but_never_credited(tmp_path: Path) -> None:
    flow = '[save]\nchecks = ["schema", "references", "assembly_lint", "assembly_operations"]\n'
    results = order(project(tmp_path, steps(*VALID), flow=flow))
    assert {subject: codes(each) for subject, each in results.items()} == {
        subject: ["check.excluded"] for subject in (*(each["id"] for each in VALID), "product")
    }
    assert {each.status.value for each in results.values()} == {"unknown"}
