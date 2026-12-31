# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The v8 project-file contracts against design-v8.3's own TOML examples (bead bhn-yxm1r.3, M1.3).

Each TOML example of §§2, 6 and 7, §2's operation example included (M4.8), is a fixture under
tests/fixtures/project/; tomllib parses it and the generated model and the published schema both accept it. §5's
flow-graph example and a materials, interfaces and decision file are fixtures too. v4's ``process = "fdm"`` with
``[process.fdm]`` gives the named ``save.invalid`` finding."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.config.machine_library_schema import MachineLibrary
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmHints
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.decision_schema import DecisionFile
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.machines_schema import ProjectMachines
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile, PartParameterRange
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.validation import schema_at
from benchhand_core.config.lines import parse_error_position
from benchhand_core.project.toml import parse_toml
from pydantic import BaseModel, ValidationError

FIXTURES = Path(__file__).parent / "fixtures" / "project"
CONTRACTS = "https://benchhand.dev/contracts/"
PART_ID = CONTRACTS + "project/part.schema.json"

# Each fixture, the contract it is, and that contract's generated root model.
CASES: list[tuple[str, str, type[BaseModel]]] = [
    ("part-fdm.toml", "project/part", PartFile),
    ("part-string-parameter.toml", "project/part", PartFile),
    ("benchhand-build-inputs.toml", "config/benchhand", BenchhandConfig),
    ("flow-checks.toml", "project/flow", FlowFile),
    ("flow-graph.toml", "project/flow", FlowFile),
    ("requirements-req-007.toml", "project/requirements", RequirementsFile),
    ("assembly-occurrence.toml", "project/assembly", AssemblyFile),
    ("assembly-operation.toml", "project/assembly", AssemblyFile),
    ("machines-h2d.toml", "config/machine-library", MachineLibrary),
    ("machines-h2d.toml", "project/machines", ProjectMachines),
    ("materials.toml", "project/materials", MaterialsFile),
    ("interfaces.toml", "project/interfaces", InterfacesFile),
]


def _fixture(name: str) -> dict[str, Any]:
    return tomllib.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _front_matter(name: str) -> dict[str, Any]:
    _, front, _ = (FIXTURES / name).read_text(encoding="utf-8").split("+++\n", 2)
    return tomllib.loads(front)


@pytest.mark.parametrize(("name", "contract", "model"), CASES, ids=[f"{c[0]}-{c[1]}" for c in CASES])
def test_each_example_parses_and_both_the_model_and_the_schema_accept_it(
    name: str, contract: str, model: type[BaseModel]
) -> None:
    document = _fixture(name)

    assert violations(f"{CONTRACTS}{contract}.schema.json", document) == []
    model.model_validate(document)


def test_a_decision_s_front_matter_is_its_contract() -> None:
    front = _front_matter("DR-001-print-the-head-in-petg.md")

    assert violations(CONTRACTS + "project/decision.schema.json", front) == []
    decision = DecisionFile.model_validate(front)
    assert decision.approval is not None and decision.approval.channel.value == "chat"


def test_the_made_fdm_part_keeps_its_range_and_typed_hints() -> None:
    part = PartFile.model_validate(_fixture("part-fdm.toml"))

    assert part.supply.value == "make"
    assert part.parameters is not None
    assert part.parameters["wall"] == PartParameterRange(value=2.4, min=1.6, max=4.0)
    assert part.hints is not None and isinstance(part.hints.fdm, FdmHints)
    assert (part.hints.fdm.walls, part.hints.fdm.orientation) == (3, "as-modelled")


def test_the_string_parameter_and_the_input_binding_stay_as_written() -> None:
    """design-v8.3 §2: strings are passed as they are, and [inputs] names a [build.inputs] entry."""
    part = PartFile.model_validate(_fixture("part-string-parameter.toml"))
    config = BenchhandConfig.model_validate(_fixture("benchhand-build-inputs.toml"))

    assert part.parameters == {"engraving": "LMP", "text_size": 8.0}
    assert part.inputs == {"font_path": "font"}
    assert config.build is not None and config.build.inputs == {"font": "assets/fonts/base-engraving.ttf"}


def test_v4_s_process_table_is_a_named_parse_finding() -> None:
    finding = parse_toml("parts/LMP-0004/part.toml", (FIXTURES / "part-process-table.toml").read_text())

    assert isinstance(finding, Finding)
    assert (finding.code, finding.path, finding.line, finding.column) == (
        "save.invalid",
        "parts/LMP-0004/part.toml",
        7,
        13,
    )


@pytest.mark.parametrize(
    "text",
    ["mass = " + "9" * 5000 + "\n", "[" + ".".join(["a"] * 5000) + "]\n"],
    ids=["integer-too-long", "nested-too-deep"],
)
def test_a_refusal_whose_error_has_no_position_names_only_the_file(text: str) -> None:
    """An overlong integer (a plain ValueError) and nesting past the recursion limit say where nothing is, so the
    finding has no line or column rather than a guessed one."""
    finding = parse_toml("parts/LMP-0004/part.toml", text)

    assert isinstance(finding, Finding)
    assert (finding.code, finding.path, finding.line, finding.column) == (
        "save.invalid",
        "parts/LMP-0004/part.toml",
        None,
        None,
    )


@pytest.mark.parametrize(
    "error", [ValueError("Exceeds the limit"), RecursionError()], ids=["value", "recursion"]
)
def test_an_error_that_is_not_a_toml_decode_error_has_no_position(error: ValueError | RecursionError) -> None:
    """The no-position branch alone, whichever input makes tomllib raise such an error."""
    assert parse_error_position(error, "mass = 1\n") == (None, None)


def test_a_valid_file_parses_to_its_document() -> None:
    assert parse_toml("parts/LMP-0004/part.toml", (FIXTURES / "part-fdm.toml").read_text()) == _fixture(
        "part-fdm.toml"
    )


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"make_buy": "make"}, ""),
        ({"supply": "made"}, "/supply"),
        ({"step": "head.step"}, ""),
        ({"parameters": {"engraving": "x" * 257}}, "/parameters/engraving"),
        ({"parameters": {"2wall": 2.4}}, "/parameters/2wall"),
        ({"hints": {"fdm": {"infill_pct": 120}}}, "/hints/fdm/infill_pct"),
        ({"hints": {"fdm": {"infill_pct": -1}}}, "/hints/fdm/infill_pct"),
        ({"model": "../other/model.py"}, "/model"),
    ],
)
def test_a_part_that_breaks_its_contract_is_refused_at_the_field(
    change: dict[str, Any], pointer: str
) -> None:
    part = _fixture("part-fdm.toml") | change

    assert pointer in [violation.pointer for violation in violations(PART_ID, part)]


@pytest.mark.parametrize("infill", [0, 100])
def test_infill_at_either_end_of_its_range_passes(infill: int) -> None:
    assert FdmHints.model_validate({"infill_pct": infill}).infill_pct == infill


def test_a_hints_table_for_a_process_without_a_plugin_is_kept() -> None:
    """A part of an unsupported process gets unknown checks, never a schema failure (design-v8.3 §2)."""
    part = _fixture("part-fdm.toml") | {"process": "cnc", "hints": {"cnc": {"stock": "50x50x20"}}}

    assert violations(PART_ID, part) == []


def test_a_library_machine_needs_its_four_fields_and_an_override_needs_none() -> None:
    machine = _fixture("machines-h2d.toml")["h2d"]
    partial = {"h2d": {key: value for key, value in machine.items() if key != "hotend_max_c"}}

    with pytest.raises(ValidationError, match="hotend_max_c"):
        MachineLibrary.model_validate(partial)
    assert violations(CONTRACTS + "project/machines.schema.json", {"h2d": {"nozzle_mm": [0.6]}}) == []


def test_a_machine_refuses_an_unknown_field() -> None:
    library = _fixture("machines-h2d.toml")
    library["h2d"]["nozzel_mm"] = [0.4]

    assert [
        violation.pointer
        for violation in violations(CONTRACTS + "config/machine-library.schema.json", library)
    ] == ["/h2d"]


def test_an_occurrence_names_a_part_or_a_subassembly_never_both() -> None:
    occurrence = _fixture("assembly-occurrence.toml")
    occurrence["occurrence"]["ring-elbow"]["sub"] = "arm"

    assert violations(CONTRACTS + "project/assembly.schema.json", occurrence) != []


def test_a_requirement_limit_needs_a_bound() -> None:
    requirements = _fixture("requirements-req-007.toml")
    requirements["REQ-007"]["limit"] = {"unit": "g"}

    assert violations(CONTRACTS + "project/requirements.schema.json", requirements) != []


def _refusals(contract: str, document: object) -> list[tuple[str, str, str | None]]:
    """Each violation as (pointer, failing keyword, missing property)."""
    return [
        (violation.pointer, violation.schema_path.rpartition("/")[2], violation.missing)
        for violation in violations(f"{CONTRACTS}{contract}.schema.json", document)
    ]


def _without(document: dict[str, Any], key: str) -> dict[str, Any]:
    return {name: value for name, value in document.items() if name != key}


@pytest.mark.parametrize(
    ("supply", "process", "refusals"),
    [
        ("make", "fdm", []),
        ("make", "cnc", []),
        ("make", None, [("", "required", "process")]),
        ("buy", None, []),
        ("existing", None, []),
        ("buy", "fdm", [("", "not", None)]),
        ("existing", "fdm", [("", "not", None)]),
    ],
)
def test_a_made_part_names_its_process_and_no_other_part_does(
    supply: str, process: str | None, refusals: list[tuple[str, str, str | None]]
) -> None:
    """design-v8.3 §2: process is the plugin id of a made part. An id with no plugin is kept (§6)."""
    part = _without(_fixture("part-fdm.toml"), "process") | {"supply": supply}
    if process is not None:
        part["process"] = process

    assert _refusals("project/part", part) == refusals


@pytest.mark.parametrize(
    ("sourcing", "refusals"),
    [
        ({"manufacturer": "SPIROL", "mpn": "CMPL 4 X 8 EK CL8000"}, []),
        ({"supplier": "Desk Co"}, []),
        ({"manufacturer": "SPIROL", "mpn": "CMPL 4 X 8 EK CL8000", "supplier": "Desk Co"}, []),
        ({"supplier": "SPIROL", "mpn": "CMPL 4 X 8 EK CL8000"}, [("", "dependentRequired", None)]),
    ],
)
def test_an_mpn_is_the_manufacturer_s_and_needs_it_while_a_supplier_stands_alone(
    sourcing: dict[str, str], refusals: list[tuple[str, str, str | None]]
) -> None:
    """A manufacturer part number belongs to its manufacturer; the supplier is who sells it and may be unset."""
    part = _without(_fixture("part-fdm.toml"), "process") | {"supply": "buy"} | sourcing

    assert _refusals("project/part", part) == refusals


JOINT = {
    "type": "revolute",
    "parent": "arm_sub/arm",
    "child": "arm_sub/head",
    "axis": [0, 1, 0],
    "origin": [160, 0, 40],
    "nominal": 30,
    "range": [-45, 90],
}


def test_a_joint_with_its_geometry_and_travel_is_accepted() -> None:
    joints = {"joint": {"elbow": JOINT}}

    assert violations(CONTRACTS + "project/assembly.schema.json", joints) == []
    assert AssemblyFile.model_validate(joints).joint is not None


@pytest.mark.parametrize("field", ["axis", "origin", "nominal", "range"])
def test_a_joint_without_its_axis_origin_pose_or_travel_is_refused(field: str) -> None:
    joints = {"joint": {"elbow": _without(JOINT, field)}}

    assert _refusals("project/assembly", joints) == [("/joint/elbow", "required", field)]
    with pytest.raises(ValidationError, match=field):
        AssemblyFile.model_validate(joints)


@pytest.mark.parametrize("field", ["guides", "outputs"])
def test_a_stage_without_its_guides_or_outputs_is_refused(field: str) -> None:
    flow = _fixture("flow-graph.toml")
    flow["stages"][0] = _without(flow["stages"][0], field)

    assert _refusals("project/flow", flow) == [("/stages/0", "required", field)]


def test_a_stage_with_no_guide_or_output_says_so_with_empty_ones() -> None:
    flow = _fixture("flow-graph.toml")
    flow["stages"][0] |= {"guides": {}, "outputs": []}

    assert violations(CONTRACTS + "project/flow.schema.json", flow) == []
    stage = FlowFile.model_validate(flow).stages
    assert stage is not None and (stage[0].guides, stage[0].outputs) == ({}, [])


def test_a_material_keeps_a_process_table_without_a_plugin_and_refuses_a_scalar() -> None:
    """design-v8.3 §§2, 6: every process key of a material is a [<id>.<process>] sub-table."""
    materials = _fixture("materials.toml")
    material = next(iter(materials))
    kept = {material: materials[material] | {"cnc": {"feed_mm_min": 800}}}
    scalar = {material: materials[material] | {"cnc": True}}

    assert violations(CONTRACTS + "project/materials.schema.json", kept) == []
    assert MaterialsFile.model_validate(kept).root[material].model_extra == {"cnc": {"feed_mm_min": 800}}
    assert _refusals("project/materials", scalar) == [(f"/{material}/cnc", "type", None)]


@pytest.mark.parametrize(
    ("chamber", "refusals"),
    [
        ({"chamber_max_c": 65, "heated_chamber": True}, []),
        ({"heated_chamber": False}, []),
        ({"chamber_max_c": 65, "heated_chamber": False}, [("/h2d/heated_chamber", "const", None)]),
        ({"chamber_max_c": 65}, [("/h2d", "required", "heated_chamber")]),
    ],
)
def test_a_complete_machine_s_chamber_maximum_needs_a_heated_chamber(
    chamber: dict[str, Any], refusals: list[tuple[str, str, str | None]]
) -> None:
    """design-v4 §7 Validation, carried by design-v8.3 §7: chamber_max_c needs heated_chamber."""
    library = _fixture("machines-h2d.toml")
    library["h2d"] |= chamber

    assert _refusals("config/machine-library", library) == refusals


def test_an_override_s_chamber_maximum_is_checked_alone() -> None:
    """The library entry it merges over may hold heated_chamber, so the merged machine is what the rule reads."""
    assert violations(CONTRACTS + "project/machines.schema.json", {"h2d": {"chamber_max_c": 65}}) == []


RESULT = {
    "milestone": "build",
    "check": "fdm.min_feature",
    "subject": "LMP-0004",
    "status": "unknown",
    "basis": "generic",
    "reason": "wall.sampled",
    "measured": {"quantity": "mass", "value": 58.2, "unit": "g"},
    "message": "no sampled wall is thinner than one nozzle",
    "report": {"sampled_min_mm": 1.9, "samples": 4096},
}


def test_a_check_result_holds_design_v8_3_s_fields() -> None:
    assert violations(CONTRACTS + "process/check-result.schema.json", RESULT) == []
    result = CheckResult.model_validate(RESULT)
    assert (result.status.value, result.basis is not None and result.basis.value) == ("unknown", "generic")


@pytest.mark.parametrize(
    ("change", "refusals"),
    [
        ({"status": "not_applicable", "reason": None}, [("", "required", "reason")]),
        ({"status": "skipped"}, [("/status", "enum", None)]),
        ({"milestone": "draft"}, [("/milestone", "enum", None)]),
        ({"basis": "vendor"}, [("/basis", "enum", None)]),
        ({"message": None}, [("", "required", "message")]),
        ({"verdict": "ok"}, [("", "additionalProperties", None)]),
    ],
)
def test_a_check_result_outside_design_v8_3_s_shape_is_refused(
    change: dict[str, Any], refusals: list[tuple[str, str, str | None]]
) -> None:
    result = {key: value for key, value in (RESULT | change).items() if value is not None}

    assert _refusals("process/check-result", result) == refusals


@pytest.mark.parametrize("field", ["quantity", "value", "unit"])
def test_a_measured_value_without_its_quantity_value_or_unit_is_refused(field: str) -> None:
    result = RESULT | {"measured": _without(RESULT["measured"], field)}

    assert _refusals("process/check-result", result) == [("/measured", "required", field)]


WALL = {"quantity": "wall_thickness", "value": 1.2, "unit": "mm"}


@pytest.mark.parametrize(
    "limit",
    [
        {"quantity": "wall_thickness", "comparison": "at_least", "value": 0.4, "unit": "mm"},
        {"quantity": "wall_thickness", "comparison": "at_most", "value": 3, "unit": "mm"},
        {"quantity": "wall_thickness", "comparison": "within", "lower": 0.4, "upper": 3, "unit": "mm"},
    ],
)
def test_a_check_result_carries_a_typed_limit_beside_its_measured_value(limit: dict[str, Any]) -> None:
    """design-v8.8 M6.1: a limit is at_least or at_most a value, or within a closed band, in a unit of the list."""
    result = RESULT | {"measured": WALL, "limit": limit}

    assert violations(CONTRACTS + "process/check-result.schema.json", result) == []
    assert CheckResult.model_validate(result).model_dump(mode="json", exclude_none=True)["limit"] == limit


AT_LEAST = {"quantity": "wall_thickness", "comparison": "at_least", "value": 0.4, "unit": "mm"}


@pytest.mark.parametrize(
    ("limit", "refusals"),
    [
        (
            _without(AT_LEAST, "value") | {"comparison": "within", "value": 1},
            [("/limit", "required", "lower"), ("/limit", "required", "upper"), ("/limit", "not", None)],
        ),
        (
            _without(AT_LEAST, "value") | {"lower": 0.4, "upper": 3},
            [("/limit", "required", "value"), ("/limit", "not", None)],
        ),
        (_without(AT_LEAST, "value") | {"comparison": "at_most"}, [("/limit", "required", "value")]),
        (AT_LEAST | {"unit": "furlong"}, [("/limit/unit", "enum", None)]),
        (AT_LEAST | {"comparison": "near"}, [("/limit/comparison", "enum", None)]),
        (AT_LEAST | {"limit_mm": 0.4}, [("/limit", "additionalProperties", None)]),
    ],
)
def test_a_limit_outside_its_shape_is_refused(
    limit: dict[str, Any], refusals: list[tuple[str, str, str | None]]
) -> None:
    assert _refusals("process/check-result", RESULT | {"measured": WALL, "limit": limit}) == refusals


def test_a_limit_without_the_measured_value_it_bounds_is_refused() -> None:
    result = _without(RESULT, "measured") | {"limit": AT_LEAST}

    assert _refusals("process/check-result", result) == [("", "dependentRequired", None)]


OPERATION_SHAPES = (
    "ProjectOperation",
    "ProjectAcceptance",
    "ProjectToolAccess",
    "ProjectEdgeDistance",
    "ProjectInsertionPath",
    "ProjectCure",
    "ProjectRetainingSteps",
    "ProjectUnitPlacementRef",
)
"""The shapes project/assembly 0.2.0 adds for ADR-0021's operations (M4.8), and 0.3.0's unit@placement reference
(bhn-la0f7)."""


@pytest.mark.parametrize("name", OPERATION_SHAPES)
def test_each_operation_shape_has_an_example_of_its_own_that_its_schema_accepts(name: str) -> None:
    """Each shape's own example, not only a whole file's, gives it conformance fixtures."""
    schema_id = f"{CONTRACTS}project/assembly.schema.json#/$defs/{name}"
    examples = schema_at(schema_id).get("examples", [])

    assert examples
    assert [violations(schema_id, each) for each in examples] == [[]] * len(examples)
