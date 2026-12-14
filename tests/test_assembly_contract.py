# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/assembly.schema.json's roles, context groups and subassembly nesting (spec 006 B1; FR-001, FR-011 to
FR-013, FR-042), and its step kinds place, bench and hold with sub_build, retained_by, instructions and tool
envelopes (spec 006 B4; FR-015 to FR-017, FR-019, FR-024, FR-025, FR-027, FR-028, FR-053, FR-054). The schema
checks each field's shape and the per-kind conditionals. Validate checks what needs the whole record: an unknown
parent, a cycle, a second final assembly, a context group outside the context role, and every step rule that
reads other steps or parts."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations

ASSEMBLY_ID = "https://benchhand.github.io/benchhand/contracts/record/assembly.schema.json"
UI_SHARED = Path(__file__).resolve().parents[1] / "ui/shared"
ASSEMBLY_VALIDATOR = UI_SHARED / "contracts/record/assembly.validate.js"
ROLES = ["product", "context", "tooling", "kit"]
CONTEXT_GROUPS = ["mounting", "existing", "neighbours", "reference"]


def _assembly(*, occurrence: dict[str, object] | None = None, **subassembly: object) -> dict[str, Any]:
    """An assembly of one base subassembly and a nested arm subassembly with `subassembly`'s fields, which
    holds one occurrence with `occurrence`'s fields."""
    return {
        "occurrences": [{"id": "ring-base", "PN": "LMP-0011"} | (occurrence or {})],
        "subassemblies": [
            {"id": "base_sub", "title": "Base", "parts": ["LMP-0001"]},
            {"id": "arm_sub", "title": "Arm", "occurrences": ["@ring-base"]} | subassembly,
        ],
        "joints": [],
    }


def _pointers(document: dict[str, Any]) -> list[str]:
    return [violation.pointer for violation in violations(ASSEMBLY_ID, document)]


def test_an_assembly_without_the_new_fields_validates() -> None:
    assert _pointers(_assembly()) == []


@pytest.mark.parametrize("role", ROLES)
def test_an_occurrence_and_a_subassembly_take_each_role(role: str) -> None:
    assert _pointers(_assembly(occurrence={"role": role}, role=role)) == []


@pytest.mark.parametrize("group", CONTEXT_GROUPS)
def test_an_occurrence_and_a_subassembly_take_each_context_group(group: str) -> None:
    document = _assembly(
        occurrence={"role": "context", "context_group": group}, role="context", context_group=group
    )
    assert _pointers(document) == []


@pytest.mark.parametrize(
    ("document", "pointer"),
    [
        pytest.param(_assembly(occurrence={"role": "fixture"}), "/occurrences/0/role", id="occurrence-role"),
        pytest.param(_assembly(role="Product"), "/subassemblies/1/role", id="subassembly-role"),
        pytest.param(
            _assembly(occurrence={"context_group": "mount"}),
            "/occurrences/0/context_group",
            id="occurrence-context-group",
        ),
        pytest.param(
            _assembly(context_group="[Existing]"),
            "/subassemblies/1/context_group",
            id="subassembly-context-group",
        ),
    ],
)
def test_an_unknown_role_or_context_group_is_refused(document: dict[str, Any], pointer: str) -> None:
    assert _pointers(document) == [pointer]


def test_a_subassembly_nests_in_a_parent_with_its_own_placement() -> None:
    document = _assembly(
        parent="base_sub",
        placement={"translation_mm": [0, 0, 40], "rotation": {"axis": [0, 0, 1], "angle_deg": 90}},
    )
    assert _pointers(document) == []


@pytest.mark.parametrize(
    ("subassembly", "pointer"),
    [
        pytest.param({"parent": "Base sub"}, "/subassemblies/1/parent", id="parent-not-a-subassembly-id"),
        pytest.param({"parent": ""}, "/subassemblies/1/parent", id="empty-parent"),
        pytest.param(
            {"placement": {"translation_mm": "0 0 40"}},
            "/subassemblies/1/placement/translation_mm",
            id="placement-not-a-vector",
        ),
        pytest.param(
            {"placement": {"offset": [0, 0, 40]}}, "/subassemblies/1/placement", id="placement-unknown-key"
        ),
        pytest.param({"final_assembly": False}, "/subassemblies/1/final_assembly", id="final-assembly-false"),
        pytest.param(
            {"final_assembly": "yes"}, "/subassemblies/1/final_assembly", id="final-assembly-not-boolean"
        ),
    ],
)
def test_a_malformed_nesting_placement_or_final_assembly_marker_is_refused(
    subassembly: dict[str, Any], pointer: str
) -> None:
    assert _pointers(_assembly(**subassembly)) == [pointer]


def test_a_subassembly_is_marked_as_the_final_assembly() -> None:
    assert _pointers(_assembly(final_assembly=True)) == []


TORQUE_PATH_TYPES = [
    "key",
    "set_screw",
    "d_flat",
    "press_fit",
    "spline",
    "clamp",
    "pin",
    "adhesive",
    "weld",
    "braze",
    "solder",
]


def _joint_with_torque_path(path: dict[str, object]) -> dict[str, Any]:
    """An assembly whose one fixed joint transmits torque through `path`."""
    joint = {
        "id": "J-001",
        "type": "fixed",
        "parent": "LMP-0001",
        "child": "LMP-0002",
        "axis": [0, 0, 1],
        "origin": [0, 0, 0],
        "min": 0,
        "max": 0,
        "nominal": 0,
        "torque": "transmitted",
        "torque_path": path,
    }
    return _assembly() | {"joints": [joint]}


@pytest.mark.parametrize("path_type", TORQUE_PATH_TYPES)
def test_a_torque_path_takes_each_type_including_weld_braze_and_solder(path_type: str) -> None:
    assert _pointers(_joint_with_torque_path({"type": path_type})) == []


@pytest.mark.parametrize("path_type", ["welded", "Weld", "glue", ""])
def test_an_unknown_torque_path_type_is_refused(path_type: str) -> None:
    assert _pointers(_joint_with_torque_path({"type": path_type})) == ["/joints/0/torque_path/type"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_assembly_validator_agrees_on_the_torque_path_types() -> None:
    instances = [_joint_with_torque_path({"type": path_type}) for path_type in ("weld", "braze", "solder")]
    instances.append(_joint_with_torque_path({"type": "welded"}))
    script = (
        f"const {{ validate }} = await import({json.dumps(ASSEMBLY_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True] * 3 + [False]


def _published_examples(contract: str) -> list[dict[str, Any]]:
    fixture = json.loads(
        files("benchhand_contracts").joinpath(f"examples/record/{contract}.examples.json").read_text()
    )
    [root] = [case for case in fixture["cases"] if "#" not in case["schema_id"]]
    return root["valid"]


def test_the_published_examples_show_an_existing_part_and_the_assembly_structure() -> None:
    parts = _published_examples("part")
    assemblies = _published_examples("assembly")
    subassemblies = [item for document in assemblies for item in document["subassemblies"]]
    occurrences = [item for document in assemblies for item in document.get("occurrences", [])]
    assert [part["PN"] for part in parts if part["make_buy"] == "existing"] == ["LMP-0012"]
    assert [item["id"] for item in subassemblies if {"role", "parent", "placement"} <= item.keys()] == [
        "arm_sub"
    ]
    assert [item["id"] for item in subassemblies if item.get("final_assembly")] == ["final"]
    assert [item["id"] for item in occurrences if item.get("role") == "kit"] == ["ring-spare"]
    part_id = "https://benchhand.github.io/benchhand/contracts/record/part.schema.json"
    assert [violations(part_id, part) for part in parts] == [[] for _ in parts]
    assert [violations(ASSEMBLY_ID, document) for document in assemblies] == [[] for _ in assemblies]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_assembly_validator_agrees_on_the_new_fields() -> None:
    instances = [
        _assembly(
            occurrence={"role": "kit"},
            role="product",
            parent="base_sub",
            placement={"translation_mm": [0, 0, 40]},
        ),
        _assembly(final_assembly=True, context_group="reference"),
        _assembly(occurrence={"role": "fixture"}),
        _assembly(context_group="mount"),
        _assembly(parent="Base sub"),
        _assembly(final_assembly=False),
    ]
    script = (
        f"const {{ validate }} = await import({json.dumps(ASSEMBLY_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, True, False, False, False, False]


@pytest.mark.skipif(not (UI_SHARED / "node_modules/.bin/tsc").exists(), reason="needs `pnpm install` in ui/")
@pytest.mark.parametrize("contract", ["part", "assembly"])
def test_the_generated_typescript_type_takes_each_published_example(contract: str, tmp_path: Path) -> None:
    """Each published root example, the existing part's included, assigns to the contract's generated root type."""
    types = UI_SHARED / f"contracts/record/{contract}.ts"
    # The root type takes the name of the contract's TypeSpec root declaration.
    root = {"part": "Part", "assembly": "Assembly"}[contract]
    assert re.search(rf"^export (?:type|interface) {root}\b", types.read_text(), re.M)
    examples = json.dumps(_published_examples(contract), indent=2)
    (tmp_path / "check.ts").write_text(
        f"import type {{ {root} }} from {json.dumps(types.with_suffix('.js').as_posix())};\n"
        f"export const examples: {root}[] = {examples};\n"
    )
    tsconfig = {
        "compilerOptions": {"module": "NodeNext", "strict": True, "noEmit": True},
        "files": ["check.ts"],
    }
    (tmp_path / "tsconfig.json").write_text(json.dumps(tsconfig))
    run = subprocess.run(
        [str(UI_SHARED / "node_modules/.bin/tsc"), "-p", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


# The step kinds (spec 006 B4; quickstart.md scenario 1)

SEATED = {"kind": "seated", "features": ["pin_shoulder"]}
OPEN_TIME = {"status": "unknown", "reason": "the hold is not timed yet"}
DOWN = [0, 0, -1]
# A minimal valid step of each of FR-015's 13 kinds: what the kind requires, and nothing else.
MINIMAL_STEPS: dict[str, dict[str, Any]] = {
    "press_fit": {"into": "LMP-0002", "interface": "IF-001", "direction": DOWN, "acceptance": SEATED},
    "heat_set": {"into": "LMP-0002", "interface": "IF-001", "direction": DOWN, "acceptance": SEATED},
    "retaining_ring": {"into": "LMP-0002", "interface": "IF-001", "direction": DOWN, "acceptance": SEATED},
    "insert": {"into": "LMP-0002", "direction": DOWN, "acceptance": SEATED},
    "fasten": {"into": "LMP-0002", "direction": DOWN, "acceptance": SEATED},
    "join": {"into": "LMP-0002", "direction": DOWN, "acceptance": SEATED},
    "close": {"into": "LMP-0002", "closes": ["LMP-0006"]},
    "adjust": {"acceptance": {"kind": "adjusted", "features": ["pin_shoulder"]}},
    "inspect": {"acceptance": {"kind": "inspected", "features": ["pin_shoulder"]}},
    "disassemble": {"into": "LMP-0002", "direction": [0, 0, 1]},
    "place": {"into": "LMP-0002", "direction": DOWN, "acceptance": SEATED},
    "bench": {"sub_build": "arm_sub"},
    "hold": {"duration": OPEN_TIME, "fixture": "Soft-jaw vise", "orientation": [0, 0, 1]},
}


def _step(kind: str, **fields: object) -> dict[str, Any]:
    return {"id": "s1", "kind": kind, "part": "LMP-0005"} | MINIMAL_STEPS[kind] | fields


def _steps(*steps: dict[str, Any]) -> dict[str, Any]:
    return _assembly() | {"operations": list(steps)}


def _without(step: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in step.items() if name != key}


@pytest.mark.parametrize("kind", list(MINIMAL_STEPS))
def test_each_step_kind_takes_a_minimal_step_with_instructions(kind: str) -> None:
    assert len(MINIMAL_STEPS) == 13
    assert _pointers(_steps(_step(kind))) == []
    assert _pointers(_steps(_step(kind, instructions=["hold the collar"]))) == []


def test_an_unknown_step_kind_is_refused() -> None:
    assert _pointers(_steps(_step("place") | {"kind": "install"})) == ["/operations/0/kind"]


@pytest.mark.parametrize(
    "step",
    [
        pytest.param(_step("place", torque=OPEN_TIME), id="place-with-torque"),
        pytest.param(_step("place", closes=["LMP-0006"]), id="place-with-closes"),
        pytest.param(_step("place", duration=OPEN_TIME), id="place-with-a-hold-field"),
        pytest.param(_step("bench", into="LMP-0001"), id="bench-with-into"),
        pytest.param(_step("bench", tools=["Vise"]), id="bench-with-tools"),
        pytest.param(_step("hold", retained_by=["s2"]), id="hold-with-retained-by"),
        pytest.param(_step("hold", direction=DOWN), id="hold-with-direction"),
        pytest.param(_step("fasten", retained_by=["s2"]), id="fasten-with-retained-by"),
        pytest.param(_step("fasten", fixture="Vise"), id="fasten-with-a-fixture"),
        pytest.param(_without(_step("bench"), "sub_build"), id="bench-without-sub-build"),
        pytest.param(_without(_step("hold"), "fixture"), id="hold-without-fixture"),
        pytest.param(_without(_step("place"), "acceptance"), id="place-unaccepted"),
    ],
)
def test_a_field_the_kind_forbids_or_lacks_is_refused(step: dict[str, Any]) -> None:
    pointers = _pointers(_steps(step))
    assert pointers
    assert all(pointer.startswith("/operations/0") for pointer in pointers)


def test_a_place_with_no_retained_by_is_accepted() -> None:
    """FR-019: validate, not the schema, requires retained_by on a product place, so sealed snapshots read."""
    assert _pointers(_steps(_step("place"))) == []


@pytest.mark.parametrize(
    "retained_by",
    [
        pytest.param(["s2"], id="one-step"),
        pytest.param(["s2", "s3"], id="two-steps"),
        pytest.param({"status": "unknown", "reason": "the pivot fastener is not chosen"}, id="unknown"),
        pytest.param(
            {"status": "not_applicable", "reason": "gravity holds it", "decision": "DR-001"},
            id="not-applicable",
        ),
    ],
)
def test_retained_by_takes_a_list_of_steps_or_an_open_fact(retained_by: object) -> None:
    assert _pointers(_steps(_step("place", retained_by=retained_by))) == []


@pytest.mark.parametrize(
    "retained_by",
    [
        pytest.param([], id="empty"),
        pytest.param(["s2", "s2"], id="repeated"),
        pytest.param(["Fasten 2"], id="not-a-step-id"),
        pytest.param({"status": "unknown"}, id="unknown-without-reason"),
        pytest.param({"status": "known", "value": "s2"}, id="known-fact"),
    ],
)
def test_a_malformed_retained_by_is_refused(retained_by: object) -> None:
    pointers = _pointers(_steps(_step("place", retained_by=retained_by)))
    assert pointers
    assert all(pointer.startswith("/operations/0/retained_by") for pointer in pointers)


@pytest.mark.parametrize(
    ("instructions", "pointer"),
    [
        pytest.param([], "/operations/0/instructions", id="empty"),
        pytest.param([" \t"], "/operations/0/instructions/0", id="blank"),
        pytest.param(["\u00a0"], "/operations/0/instructions/0", id="no-break-space"),
    ],
)
def test_an_empty_or_blank_instruction_is_refused(instructions: list[str], pointer: str) -> None:
    assert _pointers(_steps(_step("fasten", instructions=instructions))) == [pointer]


@pytest.mark.parametrize("kind", ["place", "fasten", "press_fit"])
def test_a_sub_build_id_is_a_place_or_joining_steps_part(kind: str) -> None:
    assert _pointers(_steps(_step(kind, part="arm_sub"))) == []


def test_a_sub_build_key_must_be_a_subassembly_id() -> None:
    assert _pointers(_steps(_step("fasten", sub_build="Arm sub"))) == ["/operations/0/sub_build"]


def test_a_hold_takes_a_cure_time_and_temperature() -> None:
    cure = {"time": OPEN_TIME, "temperature": OPEN_TIME}
    assert _pointers(_steps(_step("hold", cure=cure))) == []
    assert _pointers(_steps(_step("hold", cure={"temperature": OPEN_TIME}))) == ["/operations/0/cure"]


def test_a_tool_access_entry_cites_a_part_as_its_envelope() -> None:
    access = [{"tool": "1.5 mm hex key", "approach": [1, 0, 0], "envelope_part": "LMP-0014"}]
    assert _pointers(_steps(_step("fasten", tool_access=access))) == []
    access[0]["envelope_part"] = "hex key"
    assert _pointers(_steps(_step("fasten", tool_access=access))) == [
        "/operations/0/tool_access/0/envelope_part"
    ]


def _published_operation() -> dict[str, Any]:
    schema = json.loads(
        files("benchhand_contracts").joinpath("schemas/record/assembly.schema.json").read_text()
    )
    return schema["$defs"]["assembly_operation"]


def test_the_published_descriptions_name_each_frame() -> None:
    """FR-028 and FR-054: direction and approach are in the receiving part's model frame; an envelope, a file or
    a part, is in the operated part's model frame at the engaged pose."""
    operation = _published_operation()["properties"]
    access = operation["tool_access"]["items"]["properties"]
    receiving = "in the receiving part's model frame"
    operated = "in the operated part's model frame at the engaged pose"
    assert receiving in operation["direction"]["description"]
    assert receiving in access["approach"]["description"]
    assert operated in access["envelope"]["description"]
    assert operated in access["envelope_part"]["description"]


def test_the_published_examples_show_each_new_step_kind() -> None:
    steps = [step for document in _published_examples("assembly") for step in document.get("operations", [])]
    assert [step["id"] for step in steps if step["kind"] in {"place", "bench", "hold"}] == [
        "arm_bench",
        "arm_pin",
        "bushing_glue",
        "arm_install",
    ]
    assert [step["id"] for step in steps if "retained_by" in step] == ["arm_pin", "arm_install"]
    assert [step["id"] for step in steps if "cure" in step] == ["bushing_glue"]
    assert [step["id"] for step in steps if step["part"] == "arm_sub"] == ["arm_install"]
    # The main build joins the bushing to the base before it holds it, so one base remains (FR-022).
    [kinds_example] = [
        document
        for document in _published_examples("assembly")
        if any(step["kind"] == "bench" for step in document.get("operations", []))
    ]
    main_build = [
        (step["id"], step["kind"]) for step in kinds_example["operations"] if "sub_build" not in step
    ]
    assert main_build == [("bushing_bond", "join"), ("bushing_glue", "hold"), ("arm_install", "place")]
    access = [entry for step in steps for entry in step.get("tool_access", [])]
    assert [entry["envelope_part"] for entry in access if "envelope_part" in entry] == ["LMP-0014"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_assembly_validator_agrees_on_the_step_kinds() -> None:
    instances = [
        _steps(_step("place", retained_by=["s2"], instructions=["hold the collar"])),
        _steps(_step("bench", fixture="Vise", orientation=[0, 0, 1])),
        _steps(_step("hold", cure={"time": OPEN_TIME})),
        _steps(_step("fasten", part="arm_sub", sub_build="base_sub")),
        _steps(_step("place", torque=OPEN_TIME)),
        _steps(_step("bench", into="LMP-0001")),
        _steps(_step("hold", retained_by=["s2"])),
        _steps(_step("fasten", retained_by=["s2"])),
        _steps(_step("place", retained_by=["s2", "s2"])),
        _steps(_step("place", instructions=[" "])),
    ]
    script = (
        f"const {{ validate }} = await import({json.dumps(ASSEMBLY_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True] * 4 + [False] * 6
