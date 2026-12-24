# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The press brake: ``benchhand.machine.sheet/1``, its bend table and ``machine.new(process="sheet")`` (design-v8.7
§§6, 7; §14 M3.23; bead bhn-ni4ib.24).

The library and the tools run as in ``test_machines``: through the shipped chain, with the user's home in the test's
own folder. The record of §7's ``brake-a`` is the ``sheet-bracket`` fixture's ``machines.toml``. A rule that refuses a
machine is judged by the resolver, which every route to a machine passes."""

from __future__ import annotations

import copy
import json
import math
import shutil
import tomllib
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.process.sheet_schema import SheetMachine
from benchhand_core.machines import library as library_module
from benchhand_core.machines.fields import calibrated
from benchhand_core.machines.library import judge_library
from benchhand_core.machines.resolve import ResolvedMachine, resolve
from benchhand_core.machines.snapshot import snapshot_documents, snapshot_hashes
from benchhand_core.process.sheet.bend_table import NeutralK, row_k, select_bend
from benchhand_core.project.read import TOML_CAP_BYTES
from git_support import snapshot

from .test_machines import World, plain_git, run, world

__all__ = ["plain_git", "run", "world"]  # the fixtures, imported so pytest finds them

BRACKET = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "sheet-bracket"
BRAKE_A = tomllib.loads((BRACKET / "machines.toml").read_text())["brake-a"]
SHOP = {"kind": "shop", "ref": "the shop's table", "date": "2026-12-21"}
PUNCH = {"name": "straight-88", "height_mm": 100, "tip_angle_deg": 88, "tip_radius_mm": 0.8}
DIE = {"name": "v12", "v_mm": 12, "angle_deg": 88, "shoulder_radius_mm": 1.5}


def _brake(**changes: Any) -> dict[str, Any]:
    """§7's ``brake-a`` with ``changes`` laid over it."""
    return copy.deepcopy(BRAKE_A) | changes


def _bend(**changes: Any) -> dict[str, Any]:
    """The coupon row of ``brake-a`` with ``changes`` laid over it."""
    return copy.deepcopy(BRAKE_A["bends"][0]) | changes


def _refusal(entry: dict[str, Any]) -> list[tuple[str, str]]:
    """The findings that the resolver refuses ``entry`` with, each as its code and the field it names."""
    found = resolve("brake-a", entry, None)
    assert isinstance(found, tuple), "the machine resolved"
    return [(each.code, each.message.split(": ")[1]) for each in found]


def _resolved(entry: dict[str, Any]) -> SheetMachine:
    found = resolve("brake-a", entry, None)
    assert isinstance(found, ResolvedMachine), found
    assert isinstance(found.model, SheetMachine)
    return found.model


def _codes(result: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in result["findings"]]


# --- the record ---------------------------------------------------------------------------------------------------


def test_the_press_brake_example_of_the_design_loads_and_validates_as_a_library() -> None:
    library = judge_library(BRACKET, (BRACKET / "machines.toml").read_bytes())

    assert library.findings == ()
    assert list(library.entries) == ["brake-a"]
    machine = _resolved(dict(library.entries["brake-a"]))
    assert [tool.name for tool in machine.punches] == ["straight-88"]
    assert [(tool.name, tool.v_mm) for tool in machine.dies] == [("v12", 12.0)]
    assert machine.max_force_kn == 400.0
    assert machine.bed_length_mm == 1250.0
    assert [(row.material, row.thickness_mm, row.convention.value) for row in machine.bends or []] == [
        ("dc01", 2.0, "din")
    ]


def test_a_press_brake_resolves_with_the_source_of_each_field_and_snapshots_as_sheet_1() -> None:
    resolved = resolve("brake-a", BRAKE_A, {"max_force_kn": 250})
    assert isinstance(resolved, ResolvedMachine)

    documents = snapshot_documents({"sheet": resolved})

    assert resolved.provenance["max_force_kn"] == "project"
    assert resolved.provenance["punches"] == "library"
    document = documents[".benchhand/version/machines/sheet.json"].decode()
    assert document.startswith(
        '{"format":"benchhand.machine.sheet/1","id":"brake-a","machine":{"bed_length_mm":1250'
    )
    assert '"max_force_kn":250' in document
    assert '"process":"sheet","provenance"' in document


# --- refusals, each naming the field ------------------------------------------------------------------------------


def test_a_bend_row_without_a_source_is_refused_naming_the_field() -> None:
    row = _bend()
    del row["source"]

    assert _refusal(_brake(bends=[row])) == [("machine.invalid", "bends.0.source")]


def test_a_bend_row_whose_die_the_entry_lacks_is_refused_naming_the_field() -> None:
    assert _refusal(_brake(bends=[_bend(die="v99")])) == [("machine.bend_tool_unknown", "bends.0.die")]


def test_a_bend_row_whose_punch_the_entry_lacks_is_refused_naming_the_field() -> None:
    assert _refusal(_brake(bends=[_bend(punch="gooseneck")])) == [
        ("machine.bend_tool_unknown", "bends.0.punch")
    ]


def test_an_ansi_k_of_1_2_is_refused_naming_the_field() -> None:
    assert _refusal(_brake(bends=[_bend(convention="ansi", k=1.2)])) == [("machine.invalid", "bends.0.k")]


def test_a_din_k_of_2_4_is_refused_naming_the_field() -> None:
    assert _refusal(_brake(bends=[_bend(k=2.4)])) == [("machine.invalid", "bends.0.k")]


def test_a_k_table_point_over_the_convention_is_refused_naming_the_point() -> None:
    table = [{"r_over_t": 1.0, "k": 0.4}, {"r_over_t": 2.0, "k": 1.1}]
    row = _bend(convention="ansi", k_by_r_over_t=table)
    del row["k"]

    assert _refusal(_brake(bends=[row])) == [("machine.invalid", "bends.0.k_by_r_over_t.1.k")]


def test_a_k_table_with_two_points_at_one_r_over_t_is_refused_naming_the_point() -> None:
    table = [{"r_over_t": 1.0, "k": 0.8}, {"r_over_t": 1.0, "k": 0.9}]
    row = _bend(k_by_r_over_t=table)
    del row["k"]

    assert _refusal(_brake(bends=[row])) == [("machine.bend_k_form", "bends.0.k_by_r_over_t.1.r_over_t")]


@pytest.mark.parametrize(
    ("both", "field"), [(True, "bends.0"), (False, "bends.0.k_by_r_over_t")], ids=["k and a table", "neither"]
)
def test_a_bend_row_must_state_k_or_a_k_table_and_not_both(both: bool, field: str) -> None:
    row = _bend()
    if both:
        row["k_by_r_over_t"] = [{"r_over_t": 1.0, "k": 0.8}]
    else:
        del row["k"]

    assert _refusal(_brake(bends=[row])) == [("machine.invalid", field)]


def test_two_rows_with_the_same_material_thickness_punch_and_die_are_bend_k_ambiguous() -> None:
    again = _bend(k=0.8, source=SHOP)

    assert _refusal(_brake(bends=[_bend(), again])) == [("bend.k_ambiguous", "bends.1")]


def test_two_rows_whose_thickness_differs_by_under_a_hundredth_are_one_match() -> None:
    assert _refusal(_brake(bends=[_bend(), _bend(thickness_mm=2.004)])) == [("bend.k_ambiguous", "bends.1")]


def test_rows_that_differ_in_thickness_punch_die_or_material_are_not_ambiguous() -> None:
    other_die = {**DIE, "name": "v16", "v_mm": 16}
    other_punch = {**PUNCH, "name": "straight-60", "tip_angle_deg": 60}
    entry = _brake(
        punches=[PUNCH, other_punch],
        dies=[DIE, other_die],
        bends=[
            _bend(),
            _bend(thickness_mm=2.5),
            _bend(die="v16"),
            _bend(punch="straight-60"),
            _bend(material="dc04"),
        ],
    )

    assert len(_resolved(entry).bends or []) == 5


def test_a_rules_field_outside_the_named_set_of_overrides_is_refused_naming_it() -> None:
    rules = {"min_flange_v": 0.8, "max_bend_angle": 130, "source": SHOP}

    found = resolve("brake-a", _brake(rules=rules), None)

    assert isinstance(found, tuple)
    assert [(each.code, each.message.split(": ")[1]) for each in found] == [("machine.invalid", "rules")]
    assert '"max_bend_angle"' in found[0].message


def test_a_rules_table_without_a_source_is_refused_naming_the_field() -> None:
    assert _refusal(_brake(rules={"min_flange_v": 0.8})) == [("machine.invalid", "rules.source")]


def test_a_named_rule_override_with_its_source_is_accepted() -> None:
    rules = {"min_flange_v": 0.8, "hole_to_bend_t": 3.0, "corner_gap": 0.5, "source": SHOP}

    assert _resolved(_brake(rules=rules)).rules is not None


def test_a_press_brake_needs_a_punch_and_a_die_and_names_each_tool_once() -> None:
    entry = _brake()
    del entry["dies"]

    assert _refusal(entry) == [("machine.invalid", "dies")]
    assert _refusal(_brake(dies=[DIE, DIE])) == [("machine.tool_duplicate", "dies.1.name")]


def test_a_press_brake_with_a_field_of_a_printer_is_refused() -> None:
    assert _refusal(_brake(nozzle_mm=[0.4])) == [("machine.invalid", "the machine")]


@pytest.mark.parametrize("process", [None, "cnc"], ids=["no process", "an unknown process"])
def test_a_machine_of_no_known_process_is_refused_naming_the_process(process: str | None) -> None:
    entry = _brake()
    if process is None:
        del entry["process"]
    else:
        entry["process"] = process

    assert _refusal(entry) == [("machine.invalid", "process")]


# --- K reaches the plugin ---------------------------------------------------------------------------------------


def test_a_din_row_of_0_84_reaches_the_plugin_as_k_0_42() -> None:
    machine = _resolved(_brake())

    row = select_bend(machine.bends or [], "dc01", 2.0, "straight-88", "v12")

    assert row is not None
    assert row_k(row) == NeutralK(0.42)


def test_an_ansi_row_reaches_the_plugin_as_it_is_and_a_din_table_as_half() -> None:
    table = [{"r_over_t": 0.5, "k": 0.8}, {"r_over_t": 2.0, "k": 1.0}]
    ansi = _bend(convention="ansi", k=0.33, thickness_mm=1.5)
    din_table = _bend(thickness_mm=3.0, k_by_r_over_t=table)
    del din_table["k"]
    machine = _resolved(_brake(bends=[ansi, din_table]))

    rows = {row.thickness_mm: row_k(row) for row in machine.bends or []}

    assert rows == {1.5: NeutralK(0.33), 3.0: NeutralK(None, ((0.5, 0.4), (2.0, 0.5)))}
    assert (rows[1.5].scalar, rows[1.5].by_r_over_t) == (0.33, ())
    assert (rows[3.0].scalar, rows[3.0].by_r_over_t) == (None, ((0.5, 0.4), (2.0, 0.5)))


def test_a_measured_thickness_matches_a_row_to_a_hundredth_of_a_millimetre() -> None:
    bends = _resolved(_brake()).bends or []

    assert select_bend(bends, "dc01", 1.996, "straight-88", "v12") is bends[0]
    assert select_bend(bends, "dc01", 2.011, "straight-88", "v12") is None
    assert select_bend(bends, "dc04", 2.0, "straight-88", "v12") is None


def test_no_row_is_chosen_among_several_with_one_key() -> None:
    bends = _resolved(_brake()).bends or []

    assert select_bend([*bends, *bends], "dc01", 2.0, "straight-88", "v12") is None


# --- the tools ----------------------------------------------------------------------------------------------------


def test_machine_new_of_a_press_brake_without_a_die_returns_it_as_missing_and_writes_nothing(
    world: World, tmp_path: Path
) -> None:
    before = snapshot(tmp_path)

    result = world.call("machine.new", {"process": "sheet", "id": "brake-a", "fields": {"punches": [PUNCH]}})

    assert result["status"] == "refused"
    assert _codes(result) == ["machine.field_missing"]
    assert result["payload"]["written"] is False
    assert [(each["field"], each["type"]) for each in result["payload"]["missing"]] == [
        ("dies", "list of tables")
    ]
    assert result["payload"]["missing"][0]["example"] == [DIE]
    assert [(action["tool"], action["arguments"]["process"]) for action in result["next_actions"]] == [
        ("machine.new", "sheet")
    ]
    assert snapshot(tmp_path) == before
    assert not (world.library / "machines.toml").exists()


def test_machine_new_of_a_press_brake_with_no_fields_returns_the_punches_and_the_dies(world: World) -> None:
    result = world.call("machine.new", {"process": "sheet", "id": "brake-a"})

    assert [each["field"] for each in result["payload"]["missing"]] == ["punches", "dies"]
    assert not (world.library / "machines.toml").exists()


def test_machine_new_writes_a_press_brake_to_the_library(world: World) -> None:
    fields = {"punches": [PUNCH], "dies": [DIE], "max_force_kn": 400}

    result = world.call("machine.new", {"process": "sheet", "id": "brake-a", "fields": fields})

    assert result["status"] == "ok", result
    assert result["payload"]["process"] == "sheet"
    assert result["payload"]["machine"] == {"process": "sheet", **fields}
    written = tomllib.loads((world.library / "machines.toml").read_text())
    assert written == {"brake-a": {"process": "sheet", **fields}}


def test_machine_new_writes_nothing_for_a_bend_row_whose_die_the_entry_lacks(world: World) -> None:
    fields = {"punches": [PUNCH], "dies": [DIE], "bends": [_bend(die="v99")]}

    result = world.call("machine.new", {"process": "sheet", "id": "brake-a", "fields": fields})

    assert result["status"] == "error"
    assert _codes(result) == ["machine.bend_tool_unknown"]
    assert "bends.0.die" in result["findings"][0]["message"]
    assert not (world.library / "machines.toml").exists()


def test_machine_new_of_a_press_brake_with_a_printers_fields_writes_nothing(world: World) -> None:
    fields = {"punches": [PUNCH], "dies": [DIE], "nozzle_mm": [0.4]}

    result = world.call("machine.new", {"process": "sheet", "id": "brake-a", "fields": fields})

    assert result["status"] == "error"
    assert not (world.library / "machines.toml").exists()


def test_machine_edit_replaces_the_bend_table_and_names_the_field_it_set(world: World) -> None:
    world.library.mkdir(parents=True)
    (world.library / "machines.toml").write_bytes((BRACKET / "machines.toml").read_bytes())

    result = world.call("machine.edit", {"id": "brake-a", "fields": {"bends": [_bend(k=0.8)]}})

    assert result["status"] == "ok", result
    assert (result["payload"]["process"], result["payload"]["changed"]) == ("sheet", ["bends"])
    assert tomllib.loads((world.library / "machines.toml").read_text())["brake-a"]["bends"][0]["k"] == 0.8


def test_machine_edit_of_a_bend_row_to_an_unknown_die_is_an_error_and_keeps_the_library(world: World) -> None:
    world.library.mkdir(parents=True)
    file = world.library / "machines.toml"
    file.write_bytes((BRACKET / "machines.toml").read_bytes())

    result = world.call("machine.edit", {"id": "brake-a", "fields": {"bends": [_bend(die="v99")]}})

    assert result["status"] == "error"
    assert _codes(result) == ["machine.bend_tool_unknown"]
    assert file.read_bytes() == (BRACKET / "machines.toml").read_bytes()


def test_a_project_resolves_its_sheet_machine_and_machine_list_shows_it_calibrated(
    world: World, tmp_path: Path
) -> None:
    folder = tmp_path / "bracket"
    shutil.copytree(BRACKET, folder)
    opened = world.call("project.open", {"folder": str(folder), "init": True})
    assert opened["status"] == "ok", opened

    listed = world.call("machine.list", {})
    shown = world.call("machine.show", {"process": "sheet"})

    assert listed["payload"]["in_use"] == [{"process": "sheet", "id": "brake-a", "resolved": True}]
    assert listed["payload"]["library"] == []
    assert listed["payload"]["project"] == ["brake-a"]
    assert shown["status"] == "ok", shown
    assert shown["payload"]["process"] == "sheet"
    assert shown["payload"]["provenance"]["bends"] == "project"


def test_a_project_with_a_sheet_part_and_no_sheet_machine_gets_machine_missing_for_sheet(
    world: World, tmp_path: Path
) -> None:
    folder = tmp_path / "bracket"
    shutil.copytree(BRACKET, folder)
    text = (folder / "benchhand.toml").read_text().replace('[machines]\nsheet = "brake-a"\n', "")
    (folder / "benchhand.toml").write_text(text)
    opened = world.call("project.open", {"folder": str(folder), "init": True})
    assert opened["status"] == "ok", opened

    listed = world.call("machine.list", {})

    assert _codes(listed) == ["machine.missing"]
    assert [(action["tool"], action["arguments"]) for action in listed["next_actions"]] == [
        ("machine.new", {"process": "sheet"})
    ]


# --- a machine of the wrong process -------------------------------------------------------------------------------

H2D_TOML = (
    '[h2d]\nprocess = "fdm"\nbuild_volume_mm = [325, 320, 325]\nnozzle_mm = [0.4]\nhotend_max_c = 350\n'
)
MISMATCHES = {
    "a printer named for sheet": ("sheet", "h2d", "fdm"),
    "a press brake named for fdm": ("fdm", "brake-a", "sheet"),
}


@pytest.mark.parametrize(("process", "machine_id", "other"), MISMATCHES.values(), ids=MISMATCHES.keys())
def test_a_machine_of_another_process_is_never_the_machine_a_process_uses(
    world: World, tmp_path: Path, process: str, machine_id: str, other: str
) -> None:
    world.library.mkdir(parents=True)
    (world.library / "machines.toml").write_text(H2D_TOML)
    folder = tmp_path / "bracket"
    shutil.copytree(BRACKET, folder)
    text = (folder / "benchhand.toml").read_text()
    (folder / "benchhand.toml").write_text(text.replace('sheet = "brake-a"', f'{process} = "{machine_id}"'))
    assert world.call("project.open", {"folder": str(folder), "init": True})["status"] == "ok"

    listed = world.call("machine.list", {})
    shown = world.call("machine.show", {"process": process})
    by_id = world.call("machine.show", {"id": machine_id})

    assert listed["payload"]["in_use"] == [{"process": process, "id": machine_id, "resolved": False}]
    mismatch = [each for each in listed["findings"] if each["code"] == "machine.process_mismatch"]
    assert [each["message"].split(": ")[1] for each in mismatch] == [f"machines.{process}"]
    assert shown["status"] == "error"
    assert _codes(shown) == ["machine.process_mismatch"]
    assert "payload" not in shown or "machine" not in (shown["payload"] or {})
    assert by_id["status"] == "ok", by_id
    assert (by_id["payload"]["id"], by_id["payload"]["process"]) == (machine_id, other)


# --- the rules table, field by field ------------------------------------------------------------------------------

SOURCE_A = {"kind": "shop", "ref": "the shop's table", "date": "2026-12-21"}
SOURCE_B = {"kind": "vendor", "ref": "the steel mill's sheet", "date": "2026-12-22"}
RULES_TOML = '\n[brake-a.rules]\nmin_flange_v = 0.8\nsource = { kind = "shop", ref = "the shop\'s table", date = "2026-12-21" }\n'


def test_a_project_rules_override_with_the_same_source_keeps_the_library_thresholds() -> None:
    library = _brake(rules={"min_flange_v": 0.8, "source": SOURCE_A})

    resolved = resolve("brake-a", library, {"rules": {"hole_to_bend_t": 3, "source": SOURCE_A}})

    assert isinstance(resolved, ResolvedMachine), resolved
    assert resolved.values["rules"] == {"min_flange_v": 0.8, "hole_to_bend_t": 3, "source": SOURCE_A}
    assert {name: source for name, source in resolved.provenance.items() if name.startswith("rules.")} == {
        "rules.min_flange_v": "library",
        "rules.hole_to_bend_t": "project",
        "rules.source.kind": "project",
        "rules.source.ref": "project",
        "rules.source.date": "project",
    }


def test_a_project_rules_override_from_another_source_that_keeps_a_threshold_is_refused() -> None:
    library = _brake(rules={"min_flange_v": 0.8, "source": SOURCE_A})

    relabelled = resolve("brake-a", library, {"rules": {"hole_to_bend_t": 3, "source": SOURCE_B}})
    restated = resolve(
        "brake-a", library, {"rules": {"min_flange_v": 0.9, "hole_to_bend_t": 3, "source": SOURCE_B}}
    )

    assert isinstance(relabelled, tuple)
    assert [(each.code, each.message.split(": ")[1]) for each in relabelled] == [
        ("machine.rules_relabel", "rules.source")
    ]
    assert "rules.min_flange_v" in relabelled[0].message
    assert isinstance(restated, ResolvedMachine), restated
    assert restated.values["rules"] == {"min_flange_v": 0.9, "hole_to_bend_t": 3, "source": SOURCE_B}


def _brake_with_rules(world: World) -> Path:
    world.library.mkdir(parents=True)
    file = world.library / "machines.toml"
    file.write_bytes((BRACKET / "machines.toml").read_bytes() + RULES_TOML.encode())
    return file


def test_machine_edit_adding_a_rule_from_the_same_source_keeps_the_other(world: World) -> None:
    file = _brake_with_rules(world)

    result = world.call(
        "machine.edit", {"id": "brake-a", "fields": {"rules": {"hole_to_bend_t": 3, "source": SOURCE_A}}}
    )

    assert result["status"] == "ok", result
    assert tomllib.loads(file.read_text())["brake-a"]["rules"] == {
        "min_flange_v": 0.8,
        "hole_to_bend_t": 3,
        "source": SOURCE_A,
    }


def test_machine_edit_adding_a_rule_from_another_source_is_refused_and_keeps_the_library(
    world: World,
) -> None:
    file = _brake_with_rules(world)
    before = file.read_bytes()

    result = world.call(
        "machine.edit", {"id": "brake-a", "fields": {"rules": {"hole_to_bend_t": 3, "source": SOURCE_B}}}
    )

    assert result["status"] == "error"
    assert _codes(result) == ["machine.rules_relabel"]
    assert "rules.source" in result["findings"][0]["message"]
    assert file.read_bytes() == before


# --- calibrated only on a usable machine --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("die", "usable"), [("v99", False), ("v12", True)], ids=["an unknown die", "its die"]
)
def test_machine_list_calls_a_brake_calibrated_only_when_its_coupon_row_is_valid(
    world: World, die: str, usable: bool
) -> None:
    world.library.mkdir(parents=True)
    text = (
        (BRACKET / "machines.toml")
        .read_text()
        .replace('die = "v12"\nconvention', f'die = "{die}"\nconvention')
    )
    (world.library / "machines.toml").write_text(text)

    listed = world.call("machine.list", {})

    assert listed["status"] == "ok", listed
    assert listed["payload"]["library"] == [{"id": "brake-a", "process": "sheet", "calibrated": usable}]
    assert listed["payload"]["uncalibrated"] == ([] if usable else ["brake-a"])
    found = [(each["code"], each["message"].split(": ")[1]) for each in listed["findings"]]
    assert found == ([] if usable else [("machine.bend_tool_unknown", "bends.0.die")])


# --- the snapshot names one process -------------------------------------------------------------------------------

SNAPSHOT_SCHEMA = "https://benchhand.dev/contracts/store/machine-snapshot.schema.json"
SNAPSHOT_EXAMPLES = [
    example
    for case in json.loads(
        (
            resources.files("benchhand_contracts") / "examples" / "store" / "machine-snapshot.examples.json"
        ).read_text()
    )["cases"]
    if case["schema_id"] == SNAPSHOT_SCHEMA
    for example in case["valid"]
]
FLIPS = {
    "format": {
        "benchhand.machine.fdm/1": "benchhand.machine.sheet/1",
        "benchhand.machine.sheet/1": "benchhand.machine.fdm/1",
    },
    "process": {"fdm": "sheet", "sheet": "fdm"},
}


@pytest.mark.parametrize("field", FLIPS)
@pytest.mark.parametrize("index", range(len(SNAPSHOT_EXAMPLES)))
def test_a_snapshot_whose_format_or_process_disagrees_with_its_machine_is_refused(
    index: int, field: str
) -> None:
    example = SNAPSHOT_EXAMPLES[index]
    flipped = {**example, field: FLIPS[field][example[field]]}

    assert violations(SNAPSHOT_SCHEMA, example) == []
    assert violations(SNAPSHOT_SCHEMA, flipped) != []


def test_a_snapshot_keyed_by_another_process_is_refused() -> None:
    resolved = resolve("brake-a", BRAKE_A, None)
    assert isinstance(resolved, ResolvedMachine)

    with pytest.raises(ValueError, match="the machine under fdm is the sheet machine brake-a"):
        snapshot_documents({"fdm": resolved})
    with pytest.raises(ValueError, match="the machine under fdm is the sheet machine brake-a"):
        snapshot_hashes({"fdm": resolved})


# --- the library's byte cap ---------------------------------------------------------------------------------------


def test_a_library_past_the_read_cap_is_refused_before_it_is_parsed() -> None:
    found = judge_library(BRACKET, b"#" * (TOML_CAP_BYTES + 1))
    at_cap = judge_library(BRACKET, b"#" * TOML_CAP_BYTES)

    assert [each.code for each in found.findings] == ["machine.library_invalid"]
    assert at_cap.findings == ()


def test_machine_edit_that_would_take_the_library_past_its_cap_writes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap is lowered to just over the library, so the case needs no 4 MiB of TOML: the edit's goal and the next
    read are judged by the same cap."""
    world.library.mkdir(parents=True)
    file = world.library / "machines.toml"
    file.write_bytes((BRACKET / "machines.toml").read_bytes())
    before = file.read_bytes()
    monkeypatch.setattr(library_module, "TOML_CAP_BYTES", len(before) + 16)
    bends = [_bend(), _bend(thickness_mm=3.0), _bend(thickness_mm=4.0)]

    result = world.call("machine.edit", {"id": "brake-a", "fields": {"bends": bends}})
    listed = world.call("machine.list", {})

    assert result["status"] == "error"
    assert _codes(result) == ["machine.library_invalid"]
    assert file.read_bytes() == before
    assert listed["status"] == "ok", listed
    assert [each["id"] for each in listed["payload"]["library"]] == ["brake-a"]


# --- bend lookup's numbers ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("thickness", [0.0, -2.0, math.nan, math.inf, 1e308, 0.004])
def test_a_measured_thickness_that_no_row_may_hold_is_refused_before_selection(thickness: float) -> None:
    bends = _resolved(_brake()).bends or []

    with pytest.raises(ValueError, match="a thickness must be a finite number from 0.01 to 100 mm"):
        select_bend(bends, "dc01", thickness, "straight-88", "v12")


@pytest.mark.parametrize("thickness", [1e308, 0.004, 0, 101])
def test_a_bend_row_thickness_outside_0_01_to_100_mm_is_refused_naming_the_field(thickness: float) -> None:
    assert _refusal(_brake(bends=[_bend(thickness_mm=thickness)])) == [
        ("machine.invalid", "bends.0.thickness_mm")
    ]


def test_half_a_hundredth_of_a_millimetre_rounds_up() -> None:
    bends = _resolved(_brake(bends=[_bend(thickness_mm=2.0), _bend(thickness_mm=2.01)])).bends or []

    assert select_bend(bends, "dc01", 2.005, "straight-88", "v12") is bends[1]
    assert select_bend(bends, "dc01", 1.995, "straight-88", "v12") is bends[0]
    assert select_bend(bends, "dc01", 2.0049, "straight-88", "v12") is bends[0]


# --- schema boundaries --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, True], ids=["null", "a bool"])
def test_a_null_or_a_bool_for_a_number_is_refused_in_a_definition_and_a_tool_input(
    world: World, value: object
) -> None:
    fields = {"punches": [PUNCH], "dies": [{**DIE, "v_mm": value}]}

    resolved = _refusal(_brake(bends=[_bend(k=value)]))
    result = world.call("machine.new", {"process": "sheet", "id": "brake-a", "fields": fields})

    assert resolved == [("machine.invalid", "bends.0.k")]
    assert result["status"] != "ok"
    assert not (world.library / "machines.toml").exists()


# --- a gooseneck's throat -----------------------------------------------------------------------------------------

THROATS = {
    "a bottom over its top": ({"throat_bottom_mm": 60, "throat_top_mm": 40}, "punches.0.throat_bottom_mm"),
    "a top over the height": ({"throat_top_mm": 120}, "punches.0.throat_top_mm"),
    "a bottom at the height": ({"throat_bottom_mm": 100}, "punches.0.throat_bottom_mm"),
}


@pytest.mark.parametrize(("throat", "field"), THROATS.values(), ids=THROATS.keys())
def test_a_gooseneck_whose_throat_is_out_of_order_is_refused_naming_the_field(
    throat: dict[str, float], field: str
) -> None:
    punch = {**PUNCH, "throat_depth_mm": 30, **throat}

    assert _refusal(_brake(punches=[punch])) == [("machine.tool_geometry", field)]


def test_a_gooseneck_with_its_throat_between_its_tip_and_its_height_is_accepted() -> None:
    punch = {**PUNCH, "throat_depth_mm": 30, "throat_bottom_mm": 20, "throat_top_mm": 80}

    assert _resolved(_brake(punches=[punch])).punches[0].throat_top_mm == 80


# --- a tool's geometry under the same name ------------------------------------------------------------------------

RESHAPED = {
    "the punch's tip radius": ({"punches": [{**PUNCH, "tip_radius_mm": 2.0}]}, "bends.0.punch"),
    "the die's V": ({"dies": [{**DIE, "v_mm": 16}]}, "bends.0.die"),
}
OVERRIDE_DIE_TOML = (
    '[brake-a]\n[[brake-a.dies]]\nname = "v12"\nv_mm = 16\nangle_deg = 88\nshoulder_radius_mm = 1.5\n'
)


def _stale(found: tuple[Any, ...] | list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Each ``machine.bend_stale`` of ``found``, findings or a reply's, as its code and the field it names."""
    pairs = [
        (each["code"], each["message"]) if isinstance(each, dict) else (each.code, each.message)
        for each in found
    ]
    return [(code, message.split(": ")[1]) for code, message in pairs if code == "machine.bend_stale"]


@pytest.mark.parametrize(("tools", "field"), RESHAPED.values(), ids=RESHAPED.keys())
def test_a_project_that_reshapes_a_tool_a_coupon_row_names_resolves_uncalibrated_with_bend_stale(
    tools: dict[str, Any], field: str
) -> None:
    resolved = resolve("brake-a", BRAKE_A, tools)

    assert isinstance(resolved, ResolvedMachine), resolved
    assert _stale(resolved.findings) == [("machine.bend_stale", field)]
    assert all(each.severity.value == "warning" for each in resolved.findings)
    assert "bends" not in resolved.values
    assert not calibrated(dict(resolved.values))


def test_a_project_that_reshapes_a_tool_and_restates_the_bend_rows_keeps_them() -> None:
    resolved = resolve("brake-a", BRAKE_A, {"dies": [{**DIE, "v_mm": 16}], "bends": [_bend(k=0.9)]})

    assert isinstance(resolved, ResolvedMachine), resolved
    assert resolved.findings == ()
    assert calibrated(dict(resolved.values))
    assert resolved.values["bends"][0]["k"] == 0.9


def test_machine_list_and_show_give_bend_stale_for_a_project_that_reshapes_a_die(
    world: World, tmp_path: Path
) -> None:
    world.library.mkdir(parents=True)
    (world.library / "machines.toml").write_bytes((BRACKET / "machines.toml").read_bytes())
    folder = tmp_path / "bracket"
    shutil.copytree(BRACKET, folder)
    (folder / "machines.toml").write_text(OVERRIDE_DIE_TOML)
    assert world.call("project.open", {"folder": str(folder), "init": True})["status"] == "ok"

    listed = world.call("machine.list", {})
    shown = world.call("machine.show", {"process": "sheet"})

    assert listed["payload"]["in_use"] == [{"process": "sheet", "id": "brake-a", "resolved": True}]
    assert _stale(listed["findings"]) == [("machine.bend_stale", "bends.0.die")]
    assert listed["next_actions"] == []
    assert shown["status"] == "ok", shown
    assert _stale(shown["findings"]) == [("machine.bend_stale", "bends.0.die")]
    assert "bends" not in shown["payload"]["machine"]


@pytest.mark.parametrize(("tools", "field"), RESHAPED.values(), ids=RESHAPED.keys())
def test_machine_edit_that_reshapes_a_tool_a_coupon_row_names_is_refused_and_keeps_the_library(
    world: World, tools: dict[str, Any], field: str
) -> None:
    world.library.mkdir(parents=True)
    file = world.library / "machines.toml"
    file.write_bytes((BRACKET / "machines.toml").read_bytes())
    before = file.read_bytes()

    result = world.call("machine.edit", {"id": "brake-a", "fields": tools})

    assert result["status"] == "error"
    assert _stale(result["findings"]) == [("machine.bend_stale", field)]
    assert _codes(result) == ["machine.bend_stale"]
    assert file.read_bytes() == before


def test_machine_edit_that_reshapes_a_tool_no_bend_row_names_is_written(world: World) -> None:
    world.library.mkdir(parents=True)
    file = world.library / "machines.toml"
    spare = '\n[[brake-a.dies]]\nname = "v16"\nv_mm = 16\nangle_deg = 88\nshoulder_radius_mm = 1.5\n'
    file.write_bytes((BRACKET / "machines.toml").read_bytes() + spare.encode())
    # The fixture's v12 has the 1.2 mm shoulder of flatmat's catalogue die (M3.25); the contract's example has 1.5.
    dies = [
        {**DIE, "shoulder_radius_mm": 1.2},
        {"name": "v16", "v_mm": 20, "angle_deg": 88, "shoulder_radius_mm": 2.0},
    ]

    result = world.call("machine.edit", {"id": "brake-a", "fields": {"dies": dies}})
    listed = world.call("machine.list", {})

    assert result["status"] == "ok", result
    assert result["findings"] == []
    assert tomllib.loads(file.read_text())["brake-a"]["dies"][1]["v_mm"] == 20
    assert listed["payload"]["library"] == [{"id": "brake-a", "process": "sheet", "calibrated": True}]


# --- machine.list gives each resolution's findings ----------------------------------------------------------------


def test_machine_list_gives_the_findings_of_a_machine_in_use_that_doesnt_resolve_without_machine_new(
    world: World, tmp_path: Path
) -> None:
    folder = tmp_path / "bracket"
    shutil.copytree(BRACKET, folder)
    text = (
        (folder / "machines.toml").read_text().replace('die = "v12"\nconvention', 'die = "v99"\nconvention')
    )
    (folder / "machines.toml").write_text(text)
    assert world.call("project.open", {"folder": str(folder), "init": True})["status"] == "ok"

    listed = world.call("machine.list", {})

    assert listed["payload"]["in_use"] == [{"process": "sheet", "id": "brake-a", "resolved": False}]
    found = [(each["code"], each["message"].split(": ")[1]) for each in listed["findings"]]
    assert found == [("machine.bend_tool_unknown", "bends.0.die")]
    assert listed["next_actions"] == []
