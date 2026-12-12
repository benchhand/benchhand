# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""common/finding.schema.json 1.1.1 (spec 008, B1): a finding names a project file, a tool argument, or only
its subject, never both a file and an argument (FR-043, FR-044, FR-047), with an optional 1-based line and
column (FR-007), and the marks synthetic and after_cut, which are only ever true (FR-036, FR-039). A project
path has no drive letter (1.1.1). A finding about a measured quantity can carry the measured value and its limit
as spec 005's Common.Quantity.quantity (1.2.0, B8, FR-012). A line and its column can sit beside host_path as
well as beside path, so a finding about the user's benchhand.toml points at its line (1.3.0, spec 009 FR-063).
The published schema, the checked Pydantic ``Finding`` and the generated Ajv validator agree on every case."""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ContractRefusal, Finding, violations
from contracts_gen.sources import REPO_ROOT, TYPESCRIPT_OUT

FINDING_ID = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
SCHEMA_PATH = "https://benchhand.github.io/benchhand/contracts/record/common.schema.json#/$defs/pn/pattern"
FILE_FINDING = {
    "code": "record.schema",
    "severity": "error",
    "path": "hw/product.yaml",
    "message": "bad value",
}
ARGUMENT = {"pointer": "/PN", "schema_path": SCHEMA_PATH}
ARGUMENT_FINDING = {
    "code": "chain.validation.argument_invalid",
    "severity": "error",
    "argument": ARGUMENT,
    "message": "argument PN does not match the part number pattern",
}
SUBJECT_FINDING = {
    "code": "config.unreadable",
    "severity": "warning",
    "subject": "user.toml",
    "message": "no",
}
HOST_FINDING = SUBJECT_FINDING | {"host_path": "~/.config/benchhand/user.toml"}
QUANTITY_FINDING = FILE_FINDING | {
    "subject": "LMP-0001",
    "message": "LMP-0001 wall thickness 0.8 mm is below the 1.2 mm minimum",
    "measured": {"value": 0.8, "units": "mm"},
    "limit": {"value": 1.2, "units": "mm"},
}

VALID: dict[str, dict[str, Any]] = {
    "a file finding": FILE_FINDING,
    "an argument finding with pointer and schema_path and no path": ARGUMENT_FINDING,
    "an argument at the root of the arguments": ARGUMENT_FINDING | {"argument": {**ARGUMENT, "pointer": ""}},
    "an argument finding that also names a subject": ARGUMENT_FINDING | {"subject": "LMP-0001"},
    "neither path nor argument, with a subject": SUBJECT_FINDING,
    "a host_path finding with a subject": HOST_FINDING,
    "a line beside host_path": HOST_FINDING | {"line": 2},
    "a line and column beside host_path": HOST_FINDING | {"line": 2, "column": 4},
    "line and column on a file": FILE_FINDING | {"pointer": "/name", "line": 1, "column": 1},
    "synthetic true": FILE_FINDING | {"synthetic": True},
    "after_cut true": SUBJECT_FINDING | {"after_cut": True},
    "a measured quantity and a limit quantity": QUANTITY_FINDING,
    "a measured quantity against an interval limit quantity": QUANTITY_FINDING
    | {
        "message": "LMP-0001 operating temperature 75 deg_C is outside the 20 to 60 deg_C range",
        "measured": {"value": 75, "units": "deg_C"},
        "limit": {"lower": 20, "upper": 60, "units": "deg_C"},
    },
}

INVALID: dict[str, dict[str, Any]] = {
    "both path and argument": FILE_FINDING | {"argument": ARGUMENT},
    "neither path nor argument, and no subject": {k: v for k, v in FILE_FINDING.items() if k != "path"},
    "host_path with no subject": {k: v for k, v in SUBJECT_FINDING.items() if k != "subject"}
    | {"host_path": "~/x.toml"},
    "host_path with path": FILE_FINDING | {"host_path": "~/x.toml"},
    "line 0": FILE_FINDING | {"line": 0},
    "line without path or host_path": SUBJECT_FINDING | {"line": 3},
    "line beside argument alone": ARGUMENT_FINDING | {"line": 3},
    "column without line": FILE_FINDING | {"column": 2},
    "column beside host_path without line": HOST_FINDING | {"column": 2},
    "column 0": FILE_FINDING | {"line": 1, "column": 0},
    "pointer without path": ARGUMENT_FINDING | {"pointer": "/PN"},
    "pointer beside host_path": HOST_FINDING | {"pointer": "/jobs"},
    "line 0 beside host_path": HOST_FINDING | {"line": 0},
    "synthetic false": FILE_FINDING | {"synthetic": False},
    "after_cut false": FILE_FINDING | {"after_cut": False},
    "an argument without schema_path": ARGUMENT_FINDING | {"argument": {"pointer": "/PN"}},
    "an argument with an empty schema_path": ARGUMENT_FINDING | {"argument": {**ARGUMENT, "schema_path": ""}},
    "an argument pointer that is not a JSON Pointer": ARGUMENT_FINDING
    | {"argument": {**ARGUMENT, "pointer": "PN"}},
    "an empty host_path": SUBJECT_FINDING | {"host_path": ""},
    "a path with a .. segment": FILE_FINDING | {"path": "hw/../x.yaml"},
    "an absolute path": FILE_FINDING | {"path": "/hw/x.yaml"},
    "an explicit null optional field": FILE_FINDING | {"subject": None},
    "a null host_path with a line": SUBJECT_FINDING | {"host_path": None, "line": 2},
    "a null line with a column": FILE_FINDING | {"line": None, "column": 4},
    "a Windows drive path": FILE_FINDING | {"path": "C:/hw/x.yaml"},
    "a drive-relative path": FILE_FINDING | {"path": "c:hw/x.yaml"},
    "a measured quantity in a unit outside the fixed list": QUANTITY_FINDING
    | {"measured": {"value": 0.8, "units": "inch"}},
    "a limit quantity in a unit outside the fixed list": QUANTITY_FINDING
    | {"limit": {"value": 1.2, "units": "mil"}},
    "a measured quantity with no units": QUANTITY_FINDING | {"measured": {"value": 0.8}},
    "a limit quantity with both a value and an interval": QUANTITY_FINDING
    | {"limit": {"value": 1.2, "lower": 1, "upper": 2, "units": "mm"}},
}


@pytest.mark.parametrize("case", VALID.keys())
def test_a_finding_that_names_one_location_or_its_subject_validates(case: str) -> None:
    assert violations(FINDING_ID, VALID[case]) == []


@pytest.mark.parametrize("case", INVALID.keys())
def test_a_finding_that_breaks_a_location_rule_fails(case: str) -> None:
    assert violations(FINDING_ID, INVALID[case]) != []


def _pydantic_accepts(instance: dict[str, Any]) -> bool:
    try:
        Finding.model_validate(instance)
    except ContractRefusal:
        return False
    return True


def test_the_pydantic_finding_agrees_on_every_location_rule() -> None:
    """benchhand_contracts.Finding builds every valid case and refuses every invalid one, as the schema does."""
    assert {name: _pydantic_accepts(case) for name, case in VALID.items()} == dict.fromkeys(VALID, True)
    assert {name: _pydantic_accepts(case) for name, case in INVALID.items()} == dict.fromkeys(INVALID, False)


AJV_VALIDATOR = REPO_ROOT / TYPESCRIPT_OUT / "common" / "finding.validate.js"


@pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / "ui" / "shared" / "node_modules" / "ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
def test_the_ajv_validator_agrees_on_every_location_rule(tmp_path: Path) -> None:
    """The generated Ajv validator accepts every valid case and refuses every invalid one, as Python does."""
    cases = {"valid": VALID, "invalid": INVALID}
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const {{ validate }} = await import({json.dumps(AJV_VALIDATOR.as_uri())});\n"
        f"const cases = {json.dumps(cases)};\n"
        "const results = {};\n"
        "for (const [kind, named] of Object.entries(cases)) {\n"
        "  results[kind] = Object.fromEntries(Object.entries(named).map(([name, v]) => [name, validate(v)]));\n"
        "}\n"
        "console.log(JSON.stringify(results));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    results = json.loads(output)
    assert results == {
        "valid": dict.fromkeys(VALID, True),
        "invalid": dict.fromkeys(INVALID, False),
    }


def _schema() -> dict[str, Any]:
    text = resources.files("benchhand_contracts").joinpath("schemas/common/finding.schema.json").read_text()
    return json.loads(text)


def test_path_references_the_project_path_scalar() -> None:
    schema = _schema()
    assert schema["x-version"] == "1.3.0"
    assert schema["properties"]["path"]["$ref"] == "#/$defs/ProjectPath"
    assert "path" not in schema["required"]
    assert violations(f"{FINDING_ID}#/$defs/ProjectPath", "hw/parts/LMP-0001/part.yaml") == []
    assert violations(f"{FINDING_ID}#/$defs/ProjectPath", "hw/../part.yaml") != []
    assert violations(f"{FINDING_ID}#/$defs/ProjectPath", "hw/C:/part.yaml") == []


def test_code_references_the_finding_code_scalar_with_the_1_1_1_pattern() -> None:
    # 1.1.2 only names the rule, so tool/audit can reuse it; the set of valid codes is unchanged.
    schema = _schema()
    assert schema["properties"]["code"] == {"$ref": "#/$defs/FindingCode"}
    assert schema["$defs"]["FindingCode"]["pattern"] == "^[a-z][a-z0-9]*(\\.[a-z0-9_]+)+$"


def test_measured_and_limit_quantities_refer_to_the_common_quantity() -> None:
    schema = _schema()
    for name in ("measured", "limit"):
        assert schema["properties"][name]["$ref"] == "quantity.schema.json#/$defs/quantity"
        assert name not in schema["required"]


@pytest.mark.parametrize("name", ["measured", "limit"])
def test_a_quantity_in_a_unit_outside_the_fixed_list_fails_at_its_units(name: str) -> None:
    finding = QUANTITY_FINDING | {name: {"value": 1, "units": "inch"}}
    assert [violation.pointer for violation in violations(FINDING_ID, finding)] == [f"/{name}/units"]


# The examples of common/finding 1.0.0, as published before this change.
EXAMPLES_1_0_0 = [
    {
        "code": "record.version_unsupported",
        "severity": "error",
        "path": "hw/product.yaml",
        "pointer": "/record_version",
        "message": "record_version 2 is not supported; this release reads record_version 3",
        "action": "Use the benchhand release that wrote this record; nothing was changed.",
    },
    {
        "code": "bom.unknown_part",
        "severity": "error",
        "path": "hw/bom.csv",
        "pointer": "/3/PN",
        "message": "BOM PN LMP-0099 has no hw/parts/LMP-0099/part.yaml and is not an assembly",
        "subject": "LMP-0099",
    },
]


@pytest.mark.parametrize("example", EXAMPLES_1_0_0, ids=lambda example: example["code"])
def test_a_1_0_0_finding_still_validates(example: dict[str, Any]) -> None:
    assert violations(FINDING_ID, example) == []


# The examples of common/finding 1.1.0, as published before the quantity fields.
EXAMPLES_1_1_0 = [
    *EXAMPLES_1_0_0,
    {
        "code": "chain.validation.argument_invalid",
        "severity": "error",
        "argument": ARGUMENT,
        "message": "argument PN 'lmp-1' does not match the part number pattern",
        "action": "Pass a part number such as LMP-0001.",
    },
    {
        "code": "config.unreadable",
        "severity": "warning",
        "host_path": "~/.config/benchhand/user.toml",
        "message": "user.toml can't be read: permission denied",
        "action": "Give your user read access to ~/.config/benchhand/user.toml.",
        "subject": "user.toml",
    },
    {
        "code": "record.unreadable",
        "severity": "error",
        "path": "hw/parts/LMP-0001/part.yaml",
        "line": 4,
        "column": 7,
        "message": "hw/parts/LMP-0001/part.yaml line 4 column 7: expected a value after ':'",
        "subject": "LMP-0001",
    },
]


@pytest.mark.parametrize("example", EXAMPLES_1_1_0, ids=lambda example: example["code"])
def test_a_1_1_0_finding_still_validates_without_the_quantity_fields(example: dict[str, Any]) -> None:
    assert violations(FINDING_ID, example) == []
