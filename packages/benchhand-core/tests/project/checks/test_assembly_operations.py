# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_operations`` save check over ``[[operation]]`` steps in TOML (design-v8.7 §14, M4.8; ADR-0021).

The lamp cases edit a copy of ``lamp-fdm-steps``, whose four steps pass, and run the checks through
``check_project``, the path a save takes. The kind cases write one step into a project that holds only the parts the
step names. The field and normalisation cases of ``record/test_assembly_steps.py`` run here on TOML."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from benchhand_contracts import violations
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.checks.operations import RULES, _facts
from benchhand_core.project.toml import parse_toml
from benchhand_core.record.rules.steps.normalize import normalize_step
from repo_support import CHECKOUT

from .support import edit, findings, save_checks

FIXTURES = CHECKOUT / "tests" / "fixtures"
OPERATION = "https://benchhand.dev/contracts/project/assembly.schema.json#/$defs/ProjectOperation"
FLOW = '[save]\nchecks = ["schema", "references", "assembly_lint", "assembly_operations"]\n'
OPEN = {"status": "unknown", "reason": "not designed yet"}
ASSEMBLY = "assembly.toml"
HELD = (
    'retained_by = { status = "unknown", reason = "the head pin and rings that hold the head on the upper link '
    "aren't in lamp-fdm\" }\n"
)
"""lamp-fdm-steps' retained_by of place_head, an open fact."""

# One step of each kind with only the fields it requires, on the lamp's parts: LMP-0009 into the head LMP-0004.
JOINT = {
    "into": "LMP-0004",
    "direction": [0, -1, 0],
    "acceptance": {"kind": "seated", "features": ["a", "b"]},
}
KINDS: dict[str, dict[str, Any]] = {
    "press_fit": {**JOINT, "interface": "IF-003"},
    "heat_set": {**JOINT, "interface": "IF-003"},
    "retaining_ring": {**JOINT, "interface": "IF-003"},
    "insert": JOINT,
    "fasten": JOINT,
    "join": JOINT,
    "close": {"into": "LMP-0004", "closes": ["LMP-0010"]},
    "adjust": {"acceptance": {"kind": "adjusted", "features": ["tilt"]}},
    "inspect": {"acceptance": {"kind": "inspected", "features": ["tilt"]}},
    "disassemble": {"into": "LMP-0004", "direction": [0, 1, 0]},
    "place": JOINT,
    "bench": {"sub_build": "arm_sub"},
    "hold": {"duration": OPEN, "fixture": "bench jig", "orientation": [0, 0, 1]},
}
PART_TOML = 'title = "{pn}"\nsupply = "{supply}"\n'


PNS = ("LMP-0003", "LMP-0004", "LMP-0009", "LMP-0010")


def steps_project(
    tmp_path: Path,
    steps: list[dict[str, Any]],
    *,
    existing: str = "LMP-0003",
    tables: dict[str, Any] | None = None,
    split: dict[str, list[dict[str, Any]]] | None = None,
) -> Path:
    """A project of ``steps`` alone, with the bought lamp parts LMP-0003, LMP-0004, LMP-0009 and LMP-0010 placed
    once each as ``o-<number>`` and ``existing`` the one existing part, and a flow.toml that lists
    ``assembly_operations``. ``tables`` replaces or adds assembly tables, and ``split`` writes each
    ``assembly/<name>.toml`` with its own steps."""
    root = tmp_path / "steps"
    for pn in PNS:
        part = root / "parts" / pn / "part.toml"
        part.parent.mkdir(parents=True)
        part.write_text(
            PART_TOML.format(pn=pn, supply="existing" if pn == existing else "buy"), encoding="utf-8"
        )
    occurrences = {f"o-{pn[-4:]}": {"pn": pn} for pn in PNS}
    document = {"subassembly": {"arm_sub": {"title": "Arm"}}, "occurrence": occurrences, **(tables or {})}
    (root / ASSEMBLY).write_text(tomlkit.dumps({**document, "operation": steps}), encoding="utf-8")
    for name, held in (split or {}).items():
        (root / "assembly").mkdir(exist_ok=True)
        (root / "assembly" / f"{name}.toml").write_text(tomlkit.dumps({"operation": held}), encoding="utf-8")
    (root / "flow.toml").write_text(FLOW, encoding="utf-8")
    return root


def step(kind: str, ident: str = "step", part: str = "LMP-0009", **fields: Any) -> dict[str, Any]:
    return {"id": ident, "kind": kind, "part": part, **KINDS[kind], **fields}


def lamp_steps(tmp_path: Path) -> Path:
    """A copy of lamp-fdm-steps without its font and geometry scripts, which no save check here reads."""
    root = tmp_path / "lamp"
    shutil.copytree(
        FIXTURES / "lamp-fdm-steps", root, ignore=shutil.ignore_patterns("*.ttf", "model.py", "*.md")
    )
    return root


def operations(root: Path) -> list[tuple[str, str, str | None]]:
    return findings(save_checks(root)["assembly_operations"])


def messages(root: Path, code: str) -> list[str]:
    report = save_checks(root)["assembly_operations"].report or {}
    return [each["message"] for each in report.get("findings", []) if each["code"] == code]


# --------------------------------------------------------------------------- the lamp


def test_lamp_fdm_steps_passes_and_lamp_fdm_runs_no_assembly_operations(tmp_path: Path) -> None:
    results = save_checks(lamp_steps(tmp_path))
    assert (results["assembly_operations"].status.value, results["schema"].status.value) == ("pass", "pass")
    assert "assembly_operations" not in save_checks(FIXTURES / "lamp-fdm")


@pytest.mark.parametrize(
    ("held", "expected"),
    [
        pytest.param(HELD, ("unknown", "check.excluded", ["check.excluded"]), id="passing steps"),
        pytest.param(
            "",
            ("fail", "assembly.place_unretained", ["check.excluded", "assembly.place_unretained"]),
            id="a failing step",
        ),
    ],
)
def test_assembly_operations_left_out_of_an_older_save_list_is_excluded_never_absent(
    tmp_path: Path, held: str, expected: tuple[str, str, list[str]]
) -> None:
    """An assembly with operations and a [save] list from before the check: the check still applies, and reads
    unknown with check.excluded, never a pass. A failure it finds stays a failure (design-v8.7 §2 [C-01, C-09])."""
    root = lamp_steps(tmp_path)
    edit(root, "flow.toml", ', "assembly_operations"]', "]")
    edit(root, ASSEMBLY, HELD, held)

    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, result.reason, [code for _, code, _ in findings(result)]) == expected


def test_lamp_fdm_steps_raw_passes_assembly_operations(tmp_path: Path) -> None:
    """The raw steps have every field their kind needs; the head they leave floating is assembly_order's (M4.9)."""
    assert save_checks(FIXTURES / "lamp-fdm-steps-raw")["assembly_operations"].status.value == "pass"


def test_heat_set_base_bushing_without_interface_fails_naming_the_field(tmp_path: Path) -> None:
    root = lamp_steps(tmp_path)
    edit(root, ASSEMBLY, 'into = "LMP-0001"\ninterface = "IF-001"\n', 'into = "LMP-0001"\n')

    results = save_checks(root)
    assert findings(results["assembly_operations"]) == [("fail", "operation.fields", "heat_set_base_bushing")]
    assert messages(root, "operation.fields") == [
        "heat_set_base_bushing: a heat_set operation needs interface"
    ]
    assert results["schema"].status.value == "fail"


def test_a_place_of_a_product_part_without_retained_by_fails(tmp_path: Path) -> None:
    root = lamp_steps(tmp_path)
    edit(root, ASSEMBLY, HELD, "")
    assert operations(root) == [("fail", "assembly.place_unretained", "place_head")]


@pytest.mark.parametrize(
    ("retainer", "sub_build", "expected"),
    [
        pytest.param("heat_set_head_bushing", None, [], id="a later joining step of its build"),
        pytest.param(
            "heat_set_base_bushing",
            None,
            [("fail", "assembly.retained_by_not_joining", "place_head")],
            id="an earlier step",
        ),
        pytest.param(
            "heat_set_head_bushing",
            "arm_sub",
            [("fail", "assembly.retained_by_not_joining", "place_head")],
            id="a step of another build",
        ),
        pytest.param(
            "press_the_head_pin", None, [("fail", "assembly.retained_by_unknown", "place_head")], id="no step"
        ),
    ],
)
def test_retained_by_names_a_later_joining_step_of_the_same_build(
    tmp_path: Path, retainer: str, sub_build: str | None, expected: list[tuple[str, str, str]]
) -> None:
    root = lamp_steps(tmp_path)
    edit(root, ASSEMBLY, HELD, f'retained_by = ["{retainer}"]\n')
    if sub_build is not None:
        edit(
            root,
            ASSEMBLY,
            'id = "heat_set_head_bushing"\n',
            f'id = "heat_set_head_bushing"\nsub_build = "{sub_build}"\n',
        )
    assert operations(root) == expected


# --------------------------------------------------------------------------- the kinds


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_each_kind_loads_with_its_required_fields(tmp_path: Path, kind: str) -> None:
    item = step(kind, retained_by=OPEN) if kind == "place" else step(kind)
    root = steps_project(tmp_path, [item])

    assert violations(OPERATION, item) == []
    assert (load_assembly(root).findings, operations(root)) == ((), [])


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_kind_without_a_field_it_requires_fails_naming_it(tmp_path: Path, kind: str) -> None:
    item = step(kind)
    first = RULES.required[kind][0]
    del item[first]
    root = steps_project(tmp_path, [item])

    assert ("fail", "operation.fields", "step") in operations(root)
    assert messages(root, "operation.fields") == [f"step: a {kind} operation needs {first}"]


EXISTING_CODES = {
    **dict.fromkeys(
        ("press_fit", "heat_set", "retaining_ring", "insert", "fasten", "join", "close", "bench"),
        "existing.installed",
    ),
    **dict.fromkeys(("adjust", "inspect", "hold"), "existing.equipment_operated"),
}


@pytest.mark.parametrize("kind", sorted(EXISTING_CODES))
def test_an_existing_part_as_the_part_of_a_kind_but_place_or_disassemble_fails(
    tmp_path: Path, kind: str
) -> None:
    root = steps_project(tmp_path, [step(kind, part="LMP-0003")])
    assert operations(root) == [("fail", EXISTING_CODES[kind], "step")]


@pytest.mark.parametrize("kind", ["place", "disassemble"])
def test_an_existing_part_may_be_placed_or_disassembled(tmp_path: Path, kind: str) -> None:
    item = step(kind, part="LMP-0003", retained_by=OPEN) if kind == "place" else step(kind, part="LMP-0003")
    assert operations(steps_project(tmp_path, [item])) == []


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("engagement", OPEN, "step/engagement: a place step has no engagement"),
        ("torque", OPEN, "step/torque: a place step has no torque"),
        ("retention", OPEN, "step/retention: a place step has no retention"),
        (
            "edge_distance",
            {"criterion": {}, "distance": OPEN},
            "step/edge_distance: a place operation makes no joint",
        ),
        ("closes", ["LMP-0010"], "step/closes: a place step has no closes"),
    ],
)
def test_a_place_step_with_joint_facts_or_closes_fails(
    tmp_path: Path, field: str, value: Any, message: str
) -> None:
    root = steps_project(tmp_path, [step("place", retained_by=OPEN, **{field: value})])

    assert operations(root) == [("fail", "operation.fields", "step")]
    assert messages(root, "operation.fields") == [message]
    assert load_assembly(root).findings != ()


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_instructions_on_every_kind_are_a_list_of_strings(tmp_path: Path, kind: str) -> None:
    extra: dict[str, Any] = {"retained_by": OPEN} if kind == "place" else {}
    written = steps_project(tmp_path / "text", [step(kind, instructions=["Seat it by hand"], **extra)])
    number = steps_project(tmp_path / "number", [step(kind, instructions=["Seat it by hand", 3], **extra)])

    assert (load_assembly(written).findings, operations(written)) == ((), [])
    assert operations(number) == [("fail", "operation.fields", "step")]
    assert [each.code for each in load_assembly(number).findings] == ["record.schema"]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('title = "LMP-0003"\nsupply = [', id="not TOML"),
        pytest.param('title = "LMP-0003"\nsupply = "stock"\n', id="an unlisted value"),
        pytest.param('title = "LMP-0003"\nsupply = ["existing"]\n', id="a list"),
    ],
)
def test_a_part_whose_supply_is_unreadable_leaves_the_existing_rule_unknown(
    tmp_path: Path, text: str
) -> None:
    root = steps_project(tmp_path, [step("join", part="LMP-0003")])
    (root / "parts" / "LMP-0003" / "part.toml").write_text(text, encoding="utf-8")

    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, findings(result)) == (
        "unknown",
        [("unknown", "operation.part_unread", "step")],
    )


@pytest.mark.parametrize(
    ("item", "pointer"),
    [
        pytest.param(step("close", closes=[]), "/closes", id="nothing closed"),
        pytest.param(step("close", closes=["LMP-0010", "LMP-0010"]), "/closes", id="a closed part twice"),
        pytest.param(step("join", colour="red"), "", id="a key the contract lacks"),
        pytest.param(step("fasten", torque=3), "/torque", id="a torque that is no fact"),
    ],
)
def test_assembly_operations_refuses_schema_invalid_step_fields(
    tmp_path: Path, item: dict[str, Any], pointer: str
) -> None:
    """What ProjectOperation refuses fails here too, though the normalizer reads it, so the two never disagree."""
    root = steps_project(tmp_path, [item])
    results = save_checks(root)

    assert findings(results["assembly_operations"]) == [("fail", "operation.fields", "step")]
    assert messages(root, "operation.fields")[0].startswith(f"step{pointer}: ")
    assert results["schema"].status.value == "fail"


TWICE = {f"o-{pn[-4:]}": {"pn": pn} for pn in PNS} | {
    "o-0009b": {"pn": "LMP-0009"},
    "o-0004b": {"pn": "LMP-0004"},
}
"""Each lamp part placed once, and LMP-0009 and LMP-0004 placed twice."""


@pytest.mark.parametrize(
    ("item", "named"),
    [
        pytest.param(step("join", into="@o-0004"), step("join", part="@o-0009", into="@o-0004"), id="part"),
        pytest.param(
            step("press_fit", part="LMP-0010"), step("press_fit", part="LMP-0010", into="@o-0004"), id="into"
        ),
        pytest.param(
            step("close", part="LMP-0010", into="@o-0004", closes=["LMP-0009"]),
            step("close", part="LMP-0010", into="@o-0004", closes=["@o-0009b"]),
            id="closes",
        ),
    ],
)
def test_assembly_operations_requires_a_resolved_part_or_supported_unit(
    tmp_path: Path, item: dict[str, Any], named: dict[str, Any]
) -> None:
    """A part number the assembly places twice names no one occurrence, so the step fails; @ and an occurrence id
    names one, and passes."""
    twice = steps_project(tmp_path / "pn", [item], tables={"occurrence": TWICE})
    by_id = steps_project(tmp_path / "id", [named], tables={"occurrence": TWICE})

    assert ("fail", "operation.reference_ambiguous", "step") in operations(twice)
    assert {code for _, code, _ in operations(twice)} <= {"operation.reference_ambiguous"}
    assert operations(by_id) == []


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        pytest.param(
            step("inspect", part="arm_sub"), [("fail", "operation.unit_not_installing", "step")], id="inspect"
        ),
        pytest.param(
            step("bench", part="arm_sub"), [("fail", "operation.unit_not_installing", "step")], id="bench"
        ),
        pytest.param(step("join", part="arm_sub"), [], id="join"),
        pytest.param(step("place", part="arm_sub", retained_by=OPEN), [], id="place"),
    ],
)
def test_only_a_place_or_a_joining_step_installs_a_unit(
    tmp_path: Path, item: dict[str, Any], expected: list[tuple[str, str, str]]
) -> None:
    assert operations(steps_project(tmp_path, [item])) == expected


def test_a_place_takes_its_role_from_the_nearest_subassembly_that_states_one(tmp_path: Path) -> None:
    """A bought part in an unlabelled subassembly of a tooling one is tooling, as the scene has it, so its place
    needs no retained_by; the same part in the unlabelled subassembly alone is product, and does."""
    occurrences = {f"o-{pn[-4:]}": {"pn": pn} for pn in PNS}
    nested = {
        "fixture_sub": {"title": "Fixture", "role": "tooling"},
        "jaw_sub": {"title": "Jaw", "parent": "fixture_sub"},
    }
    held = occurrences | {"o-0009": {"pn": "LMP-0009", "parent": "jaw_sub"}}
    tables = {"subassembly": nested, "occurrence": held}
    alone = {"subassembly": {"jaw_sub": {"title": "Jaw"}}, "occurrence": held}

    assert operations(steps_project(tmp_path / "tooling", [step("place")], tables=tables)) == []
    assert operations(steps_project(tmp_path / "product", [step("place")], tables=alone)) == [
        ("fail", "assembly.place_unretained", "step")
    ]


def test_a_place_whose_role_isnt_known_is_unknown_never_a_pass(tmp_path: Path) -> None:
    """With a part record that doesn't load, no role is known: a place without retained_by is unknown."""
    root = steps_project(tmp_path, [step("place")])
    (root / "parts" / "LMP-0010" / "part.toml").write_text('title = "LMP-0010"\n', encoding="utf-8")

    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, findings(result)) == (
        "unknown",
        [("unknown", "operation.role_unknown", "step")],
    )


def test_a_sub_build_in_its_own_file_comes_before_the_top_installs_its_unit(tmp_path: Path) -> None:
    """The sub-build's steps in assembly/arm.toml precede assembly.toml's place of its unit, so the unit's place
    is retained by a later joining step of the sub-build, before the install."""
    unit = [
        step("bench", ident="arm_bench", part="LMP-0004", sub_build="arm_sub"),
        step("place", ident="arm_place", sub_build="arm_sub", retained_by=["arm_ring"]),
        step("join", ident="arm_ring", part="LMP-0010", sub_build="arm_sub"),
    ]
    install = step("place", ident="install_arm", part="arm_sub", into="LMP-0003", retained_by=OPEN)
    root = steps_project(tmp_path, [install], split={"arm": unit})

    assert operations(root) == []


def test_a_step_that_names_nothing_of_the_project_fails(tmp_path: Path) -> None:
    root = steps_project(tmp_path, [step("join", part="LMP-0999", into="@nowhere")])
    assert operations(root) == [
        ("fail", "operation.reference_unknown", "step"),
        ("fail", "operation.reference_unknown", "step"),
    ]


def test_an_unreadable_assembly_is_unknown_never_a_pass(tmp_path: Path) -> None:
    root = steps_project(tmp_path, [step("join", ident="twice"), step("join", ident="twice")])
    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, result.reason) == ("unknown", "operation.input_invalid")


# --------------------------------------------------------------------------- record/test_assembly_steps.py on TOML

# #334 SubBuildTests' part numbers, as record/assembly_steps_support.py has them.
HOUSING, HANGER = "TST-0101", "TST-0102"
BENCH: dict[str, Any] = {"id": "bench-hanger", "kind": "bench", "part": HANGER, "sub_build": "hanger"}
PLACE: dict[str, Any] = {
    "id": "install-hanger",
    "kind": "place",
    "part": "hanger",
    "into": HOUSING,
    "direction": [0, 0, -1],
    "acceptance": {"kind": "engaged", "features": ["hinge_pin"]},
    "retained_by": {"status": "unknown", "reason": "the retaining joint isn't designed yet"},
}
DATASHEET = {
    "kind": "datasheet",
    "reference": "Loctite EA 9466 TDS, cure schedule",
    "url": "https://example.com/ea9466.pdf",
    "accessed": "2026-11-24",
}


def sourced(value: float, units: str) -> dict[str, Any]:
    return {
        "status": "known",
        "value": {"value": value, "units": units},
        "basis": "supplier_typical",
        "sources": [DATASHEET],
    }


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


def bond(magnet: str) -> dict[str, Any]:
    return {
        "id": f"bond-{magnet}",
        "kind": "join",
        "sub_build": "hanger",
        "part": f"@{magnet}",
        "into": HANGER,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "flush", "features": ["magnet_face", "pocket_rim"]},
        "consumables": ["epoxy"],
    }


def on_toml(items: list[dict[str, Any]]) -> list[Any]:
    """``items`` written as ``[[operation]]`` tables and parsed back, as the check reads them."""
    parsed = parse_toml(ASSEMBLY, tomlkit.dumps({"operation": items}))
    assert isinstance(parsed, dict), parsed
    return parsed["operation"]


def unit_steps() -> list[dict[str, Any]]:
    return [dict(BENCH), bond("mag-a"), bond("mag-b"), dict(PLACE)]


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
def test_bench_operations_are_normalized_strictly_on_toml(tmp_path: Path, item: dict[str, Any]) -> None:
    """record/test_assembly_steps.py's test_bench_operations_are_normalized_strictly, each case one TOML step through
    the save check."""
    root = tmp_path / "bench"
    root.mkdir()
    (root / ASSEMBLY).write_text(tomlkit.dumps({"operation": [item]}), encoding="utf-8")
    (root / "flow.toml").write_text(FLOW, encoding="utf-8")

    assert ("fail", "operation.fields", item["id"]) in operations(root)


def test_place_and_bench_steps_normalize_with_their_sub_build_on_toml() -> None:
    """record/test_assembly_steps.py's test_place_and_bench_steps_normalize_with_their_sub_build, by the project's
    rules."""
    bench, bond_a, _bond_b, place = (
        normalize_step(raw, index, raw["id"], RULES) for index, raw in enumerate(on_toml(unit_steps()))
    )
    assert (bench.kind, bench.part, bench.sub_build, bench.installs) == ("bench", HANGER, "hanger", False)
    assert (bond_a.sub_build, bond_a.installs_unit) == ("hanger", False)
    assert (place.sub_build, place.installs, place.installs_unit) == (None, True, True)


def test_the_bench_steps_are_valid_against_the_project_schema() -> None:
    """record/test_assembly_steps.py's test_the_bench_record_is_valid_against_the_schema, against
    project/assembly's ProjectOperation."""
    for item in on_toml(unit_steps()):
        assert violations(OPERATION, item) == [], item["id"]
    bare = {key: value for key, value in BENCH.items() if key != "sub_build"}
    assert violations(OPERATION, bare) != [], "a bench names its sub-build"
    assert violations(OPERATION, {**bond("mag-a"), "fixture": "bench jig"}) != []


# --------------------------------------------------------------------------- expanded placements and intervals

REPEATED = {
    **{f"o-{pn[-4:]}": {"pn": pn} for pn in PNS},
    "o-0009": {"pn": "LMP-0009", "parent": "arm_sub"},
    "arm_left": {"sub": "arm_sub"},
    "arm_right": {"sub": "arm_sub", "at": [100, 0, 0]},
}
"""Each lamp part authored once, with LMP-0009's one row in arm_sub, which arm_left and arm_right each place."""


def test_top_level_operation_rejects_pn_in_a_repeated_subassembly(tmp_path: Path) -> None:
    """LMP-0009 has one occurrence row, but arm_left and arm_right each place arm_sub, so the part number names two
    instances. Both are o-0009, so no @ reference is offered as naming one of them."""
    root = steps_project(tmp_path, [step("inspect")], tables={"occurrence": REPEATED})
    results = save_checks(root)

    assert results["schema"].status.value == "pass"
    assert findings(results["assembly_operations"]) == [("fail", "operation.reference_ambiguous", "step")]
    [message] = messages(root, "operation.reference_ambiguous")
    assert message.endswith("no occurrence id names one of them alone")


def test_an_ambiguous_pn_offers_only_the_occurrences_placed_once(tmp_path: Path) -> None:
    """With LMP-0009 at the top as well, @o-0009b names one instance and @o-0009 still names two. The count reads
    the files as parsed, so a part record that doesn't load leaves it as it is."""
    occurrences = REPEATED | {"o-0009b": {"pn": "LMP-0009"}}
    root = steps_project(tmp_path, [step("inspect")], tables={"occurrence": occurrences})
    (root / "parts" / "LMP-0010" / "part.toml").write_text('title = "LMP-0010"\n', encoding="utf-8")

    assert operations(root) == [("fail", "operation.reference_ambiguous", "step")]
    assert messages(root, "operation.reference_ambiguous")[0].endswith(": name one of @o-0009b")


def test_an_occurrence_id_in_a_repeated_subassembly_names_no_one_instance(tmp_path: Path) -> None:
    """o-0009 is one row, but arm_left and arm_right each place arm_sub, so @o-0009 names two instances and a step
    that doesn't say which fails, as the part number does (the false credit #1094 closed for part numbers)."""
    root = steps_project(tmp_path, [step("inspect", part="@o-0009")], tables={"occurrence": REPEATED})

    assert operations(root) == [("fail", "operation.reference_ambiguous", "step")]
    assert messages(root, "operation.reference_ambiguous") == [
        "step names part @o-0009, which the assembly places more than once as it expands: "
        "its subassembly is placed more than once, so no id names one instance of it"
    ]


def test_an_occurrence_id_whose_instances_cant_be_counted_is_unknown_never_a_pass(tmp_path: Path) -> None:
    """@o-0009 sits in a subassembly that no container reaches the top from, so how often it expands isn't known."""
    tables = {"occurrence": {**REPEATED, "o-0009": {"pn": "LMP-0009", "parent": "nowhere"}}}
    root = steps_project(tmp_path, [step("inspect", part="@o-0009")], tables=tables)

    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, findings(result)) == (
        "unknown",
        [("unknown", "operation.placements_unknown", "step")],
    )


@pytest.mark.parametrize("part", ["LMP-0009", "@o-0009"])
def test_a_sub_build_step_names_a_part_of_its_unit_once_per_unit(tmp_path: Path, part: str) -> None:
    """arm_sub is placed twice, so outside it LMP-0009 and @o-0009 name two instances; a step of arm_sub's sub-build
    acts once per unit and names the one in it."""
    outside = steps_project(
        tmp_path / "outside", [step("inspect", part=part)], tables={"occurrence": REPEATED}
    )
    inside = steps_project(
        tmp_path / "inside",
        [step("inspect", part=part, sub_build="arm_sub")],
        tables={"occurrence": REPEATED},
    )

    assert operations(outside) == [("fail", "operation.reference_ambiguous", "step")]
    assert operations(inside) == []


def test_a_sub_build_step_still_fails_a_part_its_unit_holds_twice(tmp_path: Path) -> None:
    """With LMP-0009 twice in arm_sub, one unit instance holds two of it: the part number names neither and fails,
    and @o-0009b, one of them, still resolves."""
    occurrences = REPEATED | {"o-0009b": {"pn": "LMP-0009", "parent": "arm_sub"}}
    by_pn = steps_project(
        tmp_path / "pn", [step("inspect", sub_build="arm_sub")], tables={"occurrence": occurrences}
    )
    by_id = steps_project(
        tmp_path / "id",
        [step("inspect", part="@o-0009b", sub_build="arm_sub")],
        tables={"occurrence": occurrences},
    )

    assert operations(by_pn) == [("fail", "operation.reference_ambiguous", "step")]
    assert messages(by_pn, "operation.reference_ambiguous")[0].endswith(": name one of @o-0009, @o-0009b")
    assert operations(by_id) == []


def test_a_sub_build_step_counts_a_part_outside_its_unit_over_the_assembly(tmp_path: Path) -> None:
    """LMP-0004 isn't in arm_sub, so a step of arm_sub's sub-build names it as any step does: placed twice at the
    top it is ambiguous, placed once it resolves."""
    twice = steps_project(
        tmp_path / "twice",
        [step("inspect", part="LMP-0004", sub_build="arm_sub")],
        tables={"occurrence": REPEATED | {"o-0004b": {"pn": "LMP-0004"}}},
    )
    once = steps_project(
        tmp_path / "once",
        [step("inspect", part="LMP-0004", sub_build="arm_sub")],
        tables={"occurrence": REPEATED},
    )

    assert operations(twice) == [("fail", "operation.reference_ambiguous", "step")]
    assert operations(once) == []


ARM_AND_HAND = {"arm_sub": {"title": "Arm"}, "hand_sub": {"title": "Hand"}}
HANDS = REPEATED | {
    "o-0004": {"pn": "LMP-0004", "parent": "arm_sub"},
    "o-0010": {"pn": "LMP-0010", "parent": "hand_sub"},
    "hand_a": {"sub": "hand_sub", "parent": "arm_sub"},
    "hand_b": {"sub": "hand_sub", "parent": "arm_sub", "at": [0, 50, 0]},
}
"""REPEATED with the head LMP-0004 in arm_sub and hand_sub, which holds LMP-0010, placed twice in arm_sub."""


def test_a_sub_build_join_fails_a_unit_its_unit_holds_twice(tmp_path: Path) -> None:
    """Each arm holds hand_a and hand_b, two instances of hand_sub, so a step of arm_sub's sub-build that installs
    hand_sub names neither, though its receiver LMP-0004 is one per arm. With hand_b gone there is one hand per
    arm, though two in the finished assembly, and the join resolves."""
    join = step("join", ident="install_hand", part="hand_sub", into="LMP-0004", sub_build="arm_sub")
    twice = steps_project(
        tmp_path / "twice", [join], tables={"subassembly": ARM_AND_HAND, "occurrence": HANDS}
    )
    one_hand = {key: value for key, value in HANDS.items() if key != "hand_b"}
    once = steps_project(
        tmp_path / "once", [join], tables={"subassembly": ARM_AND_HAND, "occurrence": one_hand}
    )
    results = save_checks(twice)

    assert results["schema"].status.value == "pass"
    assert findings(results["assembly_operations"]) == [
        ("fail", "operation.reference_ambiguous", "install_hand")
    ]
    [message] = messages(twice, "operation.reference_ambiguous")
    assert message.startswith("install_hand names part hand_sub,")
    assert operations(once) == []


def test_a_sub_build_join_fails_to_install_its_own_unit(tmp_path: Path) -> None:
    """A unit holds its parts, not another instance of itself. A join of arm_sub in arm_sub's own build fails,
    though arm_left and arm_right place two arms and neither holds the other: the unit's own count of one, which
    counts its contents, is no count of what the step installs."""
    join = step("join", ident="install_arm", part="arm_sub", into="LMP-0009", sub_build="arm_sub")
    root = steps_project(tmp_path, [join], tables={"occurrence": REPEATED})
    results = save_checks(root)

    assert results["schema"].status.value == "pass"
    assert findings(results["assembly_operations"]) == [
        ("fail", "operation.reference_unknown", "install_arm")
    ]
    [message] = messages(root, "operation.reference_unknown")
    assert message.startswith("install_arm names part arm_sub,")


def test_a_top_level_install_fails_a_unit_the_assembly_places_twice(tmp_path: Path) -> None:
    """arm_left and arm_right each place arm_sub, so a top-level place of the unit arm_sub names neither."""
    install = step("place", part="arm_sub", retained_by=OPEN)
    root = steps_project(tmp_path, [install], tables={"occurrence": REPEATED})

    assert operations(root) == [("fail", "operation.reference_ambiguous", "step")]


def test_a_unit_whose_instances_cant_be_counted_is_unknown_never_a_pass(tmp_path: Path) -> None:
    """arm_sub sits in a subassembly that isn't defined, so how often it expands isn't known."""
    install = step("place", part="arm_sub", retained_by=OPEN)
    tables = {"subassembly": {"arm_sub": {"title": "Arm", "parent": "nowhere"}}}
    root = steps_project(tmp_path, [install], tables=tables)

    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, findings(result)) == (
        "unknown",
        [("unknown", "operation.placements_unknown", "step")],
    )


# --------------------------------------------------------------------------- unit@placement (bhn-la0f7)


def test_each_placement_of_a_unit_placed_twice_at_one_level_installs_by_unit_at_placement(
    tmp_path: Path,
) -> None:
    """arm_left and arm_right each place arm_sub at the top, so arm_sub@arm_left and arm_sub@arm_right each name
    one instance of the unit, and a place of each passes the schema and assembly_operations."""
    installs = [
        step("place", ident="install_left", part="arm_sub@arm_left", into="LMP-0003", retained_by=OPEN),
        step("place", ident="install_right", part="arm_sub@arm_right", into="LMP-0003", retained_by=OPEN),
    ]
    results = save_checks(steps_project(tmp_path, installs, tables={"occurrence": REPEATED}))

    assert (results["schema"].status.value, results["assembly_operations"].status.value) == ("pass", "pass")


def test_a_bare_unit_placed_twice_stays_refused_and_names_its_placements(tmp_path: Path) -> None:
    """The unqualified arm_sub names neither arm, as #1123 made it, and the message names the references that
    each resolve."""
    root = steps_project(
        tmp_path, [step("place", part="arm_sub", retained_by=OPEN)], tables={"occurrence": REPEATED}
    )

    assert operations(root) == [("fail", "operation.reference_ambiguous", "step")]
    [message] = messages(root, "operation.reference_ambiguous")
    assert message.endswith(": name one of arm_sub@arm_left, arm_sub@arm_right")


def test_a_placement_resolves_only_in_the_steps_own_build(tmp_path: Path) -> None:
    """hand_a sits in arm_sub, which is placed twice: a step of arm_sub's sub-build acts once per arm, so
    hand_sub@hand_a names one hand there, while a top-level step names a placement in another build and fails,
    with no fall back to the whole assembly."""
    tables = {"subassembly": ARM_AND_HAND, "occurrence": HANDS}
    inside = step("join", part="hand_sub@hand_a", into="LMP-0004", sub_build="arm_sub")
    at_top = step("join", part="hand_sub@hand_a", into="LMP-0003")

    assert operations(steps_project(tmp_path / "inside", [inside], tables=tables)) == []
    top = steps_project(tmp_path / "top", [at_top], tables=tables)
    assert operations(top) == [("fail", "operation.reference_unknown", "step")]
    assert messages(top, "operation.reference_unknown") == [
        "step names part hand_sub@hand_a, whose placement hand_a sits in the build of the subassembly arm_sub, not "
        "in the step's own build: install it with a step of that build"
    ]


ONE_ARM_ONE_HAND = {key: value for key, value in HANDS.items() if key not in ("arm_right", "hand_b")}
"""HANDS with one arm, whose one hand_sub the arm holds: hand_sub is placed once in the whole assembly, in arm_sub."""


def test_a_top_level_bare_unit_placed_only_inside_a_sub_build_is_not_in_the_steps_build(
    tmp_path: Path,
) -> None:
    """bhn-93boq: hand_sub is placed once, inside arm_sub's build, so a top-level place of the bare hand_sub names
    no instance of the main build's: it fails as hand_sub@hand_a does, with no fall back to the whole assembly."""
    tables = {"subassembly": ARM_AND_HAND, "occurrence": ONE_ARM_ONE_HAND}
    bare = steps_project(tmp_path, [step("place", part="hand_sub", retained_by=OPEN)], tables=tables)

    assert operations(bare) == [("fail", "operation.reference_unknown", "step")]
    assert messages(bare, "operation.reference_unknown") == [
        "step names part hand_sub, which sits in the build of the subassembly arm_sub, not in the step's own "
        "build: install it with a step of that build"
    ]


def test_a_bare_unit_placed_in_the_steps_own_sub_build_still_installs(tmp_path: Path) -> None:
    """The twin of the case above: a step of arm_sub's sub-build installs the one hand_sub arm_sub holds."""
    tables = {"subassembly": ARM_AND_HAND, "occurrence": ONE_ARM_ONE_HAND}
    join = step("join", part="hand_sub", into="LMP-0004", sub_build="arm_sub")

    assert operations(steps_project(tmp_path, [join], tables=tables)) == []


def test_a_sub_build_bare_unit_placed_only_at_the_top_is_not_in_the_steps_build(tmp_path: Path) -> None:
    """bhn-93boq: hand_sub is placed once, at the top, so a step of arm_sub's sub-build that installs the bare
    hand_sub names no instance its own build holds: it fails rather than falling back to the whole assembly."""
    occurrences = {
        key: value for key, value in ONE_ARM_ONE_HAND.items() if key not in ("hand_a", "o-0010")
    } | {"hand_top": {"sub": "hand_sub"}, "o-0010": {"pn": "LMP-0010", "parent": "hand_sub"}}
    join = step("join", part="hand_sub", into="LMP-0004", sub_build="arm_sub")
    root = steps_project(tmp_path, [join], tables={"subassembly": ARM_AND_HAND, "occurrence": occurrences})

    assert operations(root) == [("fail", "operation.reference_unknown", "step")]
    assert messages(root, "operation.reference_unknown") == [
        "step names part hand_sub, which sits in the main build, not in the step's own build: install it with a "
        "step of that build"
    ]


def test_a_top_level_bare_unit_no_occurrence_places_installs_from_the_main_build(tmp_path: Path) -> None:
    """arm_sub is placed by no occurrence, so it nests in the top and is one instance of the main build's."""
    occurrences = {key: value for key, value in REPEATED.items() if key not in ("arm_left", "arm_right")}
    root = steps_project(
        tmp_path,
        [step("place", part="arm_sub", retained_by=OPEN)],
        tables={"subassembly": {"arm_sub": {"title": "Arm"}}, "occurrence": occurrences},
    )

    assert operations(root) == []


def test_a_bare_unit_in_many_other_builds_names_only_the_first_few(tmp_path: Path) -> None:
    """bhn-93boq: hand_sub sits once in each of four builds, none the main build, so the top-level place of the bare
    unit fails, and its message names three of those builds and counts the rest, as a placement suggestion does."""
    builds = {f"box_{number}": {"title": f"Box {number}"} for number in range(1, 5)}
    occurrences = {f"o-{pn[-4:]}": {"pn": pn} for pn in PNS} | {
        "o-0010": {"pn": "LMP-0010", "parent": "hand_sub"}
    }
    for box in builds:
        occurrences |= {f"{box}_at": {"sub": box}, f"hand_in_{box}": {"sub": "hand_sub", "parent": box}}
    tables = {"subassembly": {**builds, "hand_sub": {"title": "Hand"}}, "occurrence": occurrences}
    root = steps_project(tmp_path, [step("place", part="hand_sub", retained_by=OPEN)], tables=tables)

    assert operations(root) == [("fail", "operation.reference_unknown", "step")]
    assert messages(root, "operation.reference_unknown") == [
        "step names part hand_sub, which sits in the build of the subassembly box_1, the build of the subassembly "
        "box_2, the build of the subassembly box_3 or 1 more, not in the step's own build: install it with a step "
        "of that build"
    ]


TWO_UNITS_AT_TOP = {
    "o-0003": {"pn": "LMP-0003"},
    "o-0003b": {"pn": "LMP-0003", "parent": "outer_sub"},
    "o-0004": {"pn": "LMP-0004", "parent": "arm_sub"},
    "o-0009": {"pn": "LMP-0009", "parent": "arm_sub"},
    "o-0010": {"pn": "LMP-0010", "parent": "arm_sub"},
    "arm": {"sub": "arm_sub"},
    "outer": {"sub": "outer_sub"},
}
"""arm_sub, which holds LMP-0004, LMP-0009 and LMP-0010, and outer_sub, which holds one LMP-0003, each placed once at
the top, beside the top's own LMP-0003."""


def test_a_rejected_install_in_another_build_is_no_cutoff_for_retention(tmp_path: Path) -> None:
    """bhn-93boq: wrong-install, a step of outer_sub's build, names arm_sub, which sits in the main build, so it
    installs nothing and fails. It is no install of arm_sub either: arm_ring retains arm_place before the valid
    top-level install, so arm_place's retention passes."""
    tables = {"subassembly": {"arm_sub": {"title": "Arm"}, "outer_sub": {"title": "Outer"}}}
    root = steps_project(
        tmp_path,
        [
            step(
                "place",
                ident="wrong-install",
                part="arm_sub",
                into="LMP-0003",
                sub_build="outer_sub",
                retained_by=OPEN,
            ),
            step("place", ident="arm_place", sub_build="arm_sub", retained_by=["arm_ring"]),
            step("join", ident="arm_ring", part="LMP-0010", sub_build="arm_sub"),
            step("place", ident="install", part="arm_sub", into="@o-0003", retained_by=OPEN),
        ],
        tables={**tables, "occurrence": TWO_UNITS_AT_TOP},
    )

    assert operations(root) == [("fail", "operation.reference_unknown", "wrong-install")]


@pytest.mark.parametrize(
    ("part", "message"),
    [
        pytest.param(
            "arm_sub@nowhere",
            "step names part 'arm_sub@nowhere', but nowhere is no occurrence that places the unit arm_sub",
            id="no-occurrence",
        ),
        pytest.param(
            "arm_sub@o-0003",
            "step names part 'arm_sub@o-0003', but o-0003 is no occurrence that places the unit arm_sub",
            id="places-a-part",
        ),
        pytest.param(
            "hand_sub@arm_left",
            "step names part 'hand_sub@arm_left', but the occurrence arm_left places arm_sub, not hand_sub",
            id="places-another-unit",
        ),
        pytest.param(
            "elbow_sub@arm_left",
            "step names part 'elbow_sub@arm_left', which is no part, occurrence or subassembly of the project",
            id="no-unit",
        ),
    ],
)
def test_a_unit_at_a_placement_that_doesnt_place_it_is_an_unknown_reference(
    tmp_path: Path, part: str, message: str
) -> None:
    tables = {"subassembly": ARM_AND_HAND, "occurrence": HANDS}
    root = steps_project(
        tmp_path, [step("place", part=part, into="LMP-0003", retained_by=OPEN)], tables=tables
    )

    assert operations(root) == [("fail", "operation.reference_unknown", "step")]
    assert messages(root, "operation.reference_unknown") == [message]


def test_a_placement_that_names_a_part_too_is_no_placement(tmp_path: Path) -> None:
    """arm_left names both a part and arm_sub, which the contract forbids, so it places no one unit."""
    occurrences = REPEATED | {"arm_left": {"sub": "arm_sub", "pn": "LMP-0003"}}
    root = steps_project(
        tmp_path,
        [step("place", part="arm_sub@arm_left", retained_by=OPEN)],
        tables={"occurrence": occurrences},
    )

    assert ("fail", "operation.reference_unknown", "step") in operations(root)
    assert messages(root, "operation.reference_unknown") == [
        "step names part 'arm_sub@arm_left', whose placement arm_left names both a part and a subassembly"
    ]


def test_a_placement_whose_instances_cant_be_counted_is_unknown_never_a_pass(tmp_path: Path) -> None:
    """arm_left sits in a subassembly that isn't defined, so how often it expands isn't known."""
    occurrences = REPEATED | {"arm_left": {"sub": "arm_sub", "parent": "nowhere"}}
    root = steps_project(
        tmp_path,
        [step("place", part="arm_sub@arm_left", retained_by=OPEN)],
        tables={"occurrence": occurrences},
    )

    result = save_checks(root)["assembly_operations"]
    assert (result.status.value, findings(result)) == (
        "unknown",
        [("unknown", "operation.placements_unknown", "step")],
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        pytest.param(
            step("inspect", part="arm_sub@arm_left"),
            ("fail", "operation.unit_not_installing", "step"),
            id="not-installing",
        ),
        pytest.param(
            step("join", part="arm_sub@arm_left", sub_build="arm_sub"),
            ("fail", "operation.reference_unknown", "step"),
            id="own-unit",
        ),
    ],
)
def test_a_unit_at_a_placement_keeps_the_unit_rules(
    tmp_path: Path, item: dict[str, Any], expected: tuple[str, str, str]
) -> None:
    root = steps_project(tmp_path, [item], tables={"occurrence": REPEATED})

    assert operations(root) == [expected]


def test_a_retainer_after_the_first_install_at_a_placement_fails(tmp_path: Path) -> None:
    """arm_sub@arm_left installs arm_sub, so a joining step of arm_sub's build after it retains nothing in the
    unit."""
    sequence = [
        step("place", ident="arm_place", part="LMP-0009", sub_build="arm_sub", retained_by=["arm_ring"]),
        step("place", ident="install_left", part="arm_sub@arm_left", into="LMP-0003", retained_by=OPEN),
        step("join", ident="arm_ring", part="LMP-0010", sub_build="arm_sub"),
    ]
    root = steps_project(tmp_path, sequence, tables={"occurrence": REPEATED})

    assert operations(root) == [("fail", "assembly.retained_by_not_joining", "arm_place")]


@pytest.mark.parametrize("part", ["arm_sub@", "@arm_sub@arm_left", "LMP-0003@arm_left", "arm_sub@arm@left"])
def test_the_contract_refuses_a_malformed_unit_placement(part: str) -> None:
    assert violations(OPERATION, step("place", part=part, retained_by=OPEN)) != []
    assert violations(OPERATION, step("place", part="arm_sub@arm_left", retained_by=OPEN)) == []


TOOLED = {
    **{f"o-{pn[-4:]}": {"pn": pn} for pn in PNS},
    "o-0009": {"pn": "LMP-0009", "parent": "hand_sub"},
    "hand_in_arm": {"sub": "hand_sub", "parent": "arm_sub"},
    "hand_top": {"sub": "hand_sub", "at": [100, 0, 0]},
}
"""The bought LMP-0009 in the role-less hand_sub, placed once in arm_sub and once at the top."""


@pytest.mark.parametrize("part", ["LMP-0009", "@o-0009"])
def test_a_sub_build_place_reads_the_roles_of_the_instances_its_unit_holds(tmp_path: Path, part: str) -> None:
    """In a tooling arm_sub, the LMP-0009 that arm_sub's sub-build places is tooling, so the place needs no
    retained_by, though the hand at the top holds a product LMP-0009 that the step doesn't act on. In a role-less
    arm_sub the one it places is product, and the place fails without retained_by."""
    place = step("place", part=part, sub_build="arm_sub")
    tooling_arm = ARM_AND_HAND | {"arm_sub": {"title": "Arm", "role": "tooling"}}
    tooling = steps_project(
        tmp_path / "tooling", [place], tables={"subassembly": tooling_arm, "occurrence": TOOLED}
    )
    product = steps_project(
        tmp_path / "product", [place], tables={"subassembly": ARM_AND_HAND, "occurrence": TOOLED}
    )
    results = save_checks(tooling)

    assert results["schema"].status.value == "pass"
    assert findings(results["assembly_operations"]) == []
    assert operations(product) == [("fail", "assembly.place_unretained", "step")]


def test_the_counts_within_a_unit_hold_only_what_the_unit_holds(tmp_path: Path) -> None:
    """The index of arm_sub's sub-build holds arm_sub and the hand_sub in it, and no row for the 60 occurrences
    and the subassembly outside it, so it grows with the unit, not with the assembly."""
    outside = {f"o-{index:04}": {"pn": "LMP-0003", "at": [index, 0, 0]} for index in range(100, 160)}
    subs = ARM_AND_HAND | {"leg_sub": {"title": "Leg"}}
    occurrences = HANDS | outside | {"o-0003": {"pn": "LMP-0003", "parent": "leg_sub"}}
    root = steps_project(
        tmp_path,
        [step("inspect", sub_build="arm_sub")],
        tables={"subassembly": subs, "occurrence": occurrences},
    )
    project = load_project(root)
    assert project.assembly.document is not None

    facts = _facts(project, project.assembly.document, {"arm_sub", None})

    assert facts.within == {"arm_sub": {"arm_sub": 1, "hand_sub": 2}}


@pytest.mark.parametrize(
    "tables",
    [
        pytest.param(
            {"occurrence": {**REPEATED, "o-0009": {"pn": "LMP-0009", "parent": "nowhere"}}}, id="no sub"
        ),
        pytest.param(
            {
                "occurrence": {
                    **REPEATED,
                    "arm_left": {"sub": "arm_sub", "pn": "LMP-0003"},
                    "arm_right": {"pn": "LMP-0003"},
                }
            },
            id="placed by an occurrence that names a part too",
        ),
        pytest.param(
            {
                "subassembly": {
                    "arm_sub": {"title": "Arm"},
                    "hand_sub": {"title": "Hand", "parent": ["arm_sub"]},
                },
                "occurrence": {
                    **REPEATED,
                    "arm_left": {"sub": "arm_sub", "parent": ["hand_sub"]},
                    "o-0009": {"pn": "LMP-0009", "parent": "hand_sub"},
                },
            },
            id="a container that isn't a string",
        ),
    ],
)
def test_a_pn_whose_placements_cant_be_counted_is_unknown(tmp_path: Path, tables: dict[str, Any]) -> None:
    """A part number in a subassembly whose instances can't be counted is never a pass; one at the top still
    resolves."""
    inside = steps_project(tmp_path / "inside", [step("inspect")], tables=tables)
    top = steps_project(tmp_path / "top", [step("inspect", part="LMP-0004")], tables=tables)

    result = save_checks(inside)["assembly_operations"]
    assert (result.status.value, findings(result)) == (
        "unknown",
        [("unknown", "operation.placements_unknown", "step")],
    )
    assert operations(top) == []


def test_operation_does_not_credit_occurrence_with_both_pn_and_sub(tmp_path: Path) -> None:
    """An occurrence that names a part and a subassembly places no one part, so neither its id nor its part number
    resolves; the steps on other parts are still judged."""
    malformed = {f"o-{pn[-4:]}": {"pn": pn} for pn in PNS}
    malformed["o-0009"] = {"pn": "LMP-0009", "sub": "arm_sub"}
    items = [
        step("inspect", ident="by_id", part="@o-0009"),
        step("inspect", ident="by_pn"),
        step("join", ident="other", part="LMP-0003"),
    ]
    root = steps_project(tmp_path, items, tables={"occurrence": malformed})
    results = save_checks(root)

    assert results["schema"].status.value == "fail"
    assert findings(results["assembly_operations"]) == [
        ("fail", "operation.reference_unknown", "by_id"),
        ("fail", "operation.reference_unknown", "by_pn"),
        ("fail", "existing.installed", "other"),
    ]
    assert "both a part and a subassembly" in messages(root, "operation.reference_unknown")[0]


def reversed_of(units: str) -> dict[str, Any]:
    """A known quantity fact with a datasheet source whose interval's lower bound is above its upper."""
    return {**sourced(0, units), "value": {"lower": 2, "upper": 1, "units": units}}


CRITERION = {"property": "edge_distance", "operator": ">=", "value": 2.4, "units": "mm", "source": DATASHEET}
HOLD = {"duration": sourced(1, "h"), "fixture": "bench jig", "orientation": [0, 0, 1]}


@pytest.mark.parametrize(
    ("item", "field"),
    [
        pytest.param(step("fasten", torque=reversed_of("N_m")), "step/torque", id="torque"),
        pytest.param(step("fasten", engagement=reversed_of("mm")), "step/engagement", id="engagement"),
        pytest.param(
            step("fasten", tool_access=[{"tool": "driver", "reach": reversed_of("mm")}]),
            "step/tool_access/0/reach",
            id="reach",
        ),
        pytest.param(
            step("fasten", edge_distance={"criterion": CRITERION, "distance": reversed_of("mm")}),
            "step/edge_distance/distance",
            id="distance",
        ),
        pytest.param(step("hold", **{**HOLD, "duration": reversed_of("h")}), "step/duration", id="duration"),
        pytest.param(step("hold", **HOLD, cure={"time": reversed_of("h")}), "step/cure/time", id="cure time"),
        pytest.param(
            step("hold", **HOLD, cure={"time": sourced(1, "h"), "temperature": reversed_of("deg_C")}),
            "step/cure/temperature",
            id="cure temperature",
        ),
    ],
)
def test_assembly_operations_refuses_reversed_interval(
    tmp_path: Path, item: dict[str, Any], field: str
) -> None:
    """quantity.tsp's lower <= upper, which the JSON Schema can't state: a reversed interval on any quantity fact of
    a step fails it, naming the field, though the schema passes the step."""
    root = steps_project(tmp_path, [item])

    assert violations(OPERATION, item) == []
    assert findings(save_checks(root)["assembly_operations"]) == [("fail", "operation.fields", "step")]
    assert messages(root, "operation.fields") == [
        f"{field} must not be a reversed interval: its lower bound is above its upper"
    ]
