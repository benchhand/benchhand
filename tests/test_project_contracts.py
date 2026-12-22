# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The v8 project-file contracts against design-v8.3's own TOML examples (bead bhn-yxm1r.3, M1.3).

Each TOML example of §§2, 6 and 7, except §2's operation example, which M4.8 adds, is a fixture under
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
from benchhand_contracts.models.process.fdm_schema import FdmHints
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.decision_schema import DecisionFile
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.machines_schema import ProjectMachines
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile, PartParameterRange
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_core.project.toml import SAVE_INVALID, parse_toml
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
    assert (finding.code, finding.path, finding.line) == (SAVE_INVALID, "parts/LMP-0004/part.toml", 7)
    assert finding.column is not None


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

    assert [violation.pointer for violation in violations(PART_ID, part)][:1] == [pointer]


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
