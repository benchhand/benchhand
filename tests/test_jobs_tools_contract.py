# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs/tools contract and its four tool descriptors (spec 004, FR-026, FR-046, FR-047; data-model.md, "Tool
inputs and payloads" and "Tool descriptors"; analyze T4; critique C10, lead decision LD2)."""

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
from benchhand_contracts.models.jobs.tools_schema import JobStartInput
from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    ToolDescriptor,
    check_descriptors,
    defined_flags,
)
from pydantic import ValidationError

CONTRACTS = "https://benchhand.dev/contracts/"
TOOLS_ID = f"{CONTRACTS}jobs/tools.schema.json"
JOB_ID = f"{CONTRACTS}jobs/job.schema.json"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json"
DATA_MODEL = REPO_ROOT / "specs" / "004-jobs" / "data-model.md"
TOOLS = files("benchhand_contracts") / "tools"
TYPESPEC = REPO_ROOT / "contracts" / "jobs" / "tools.tsp"
NAMES = ["jobs.start", "jobs.status", "jobs.result", "jobs.cancel"]
INPUT_MODELS = {
    "jobs.start": "JobStartInput",
    "jobs.status": "JobStatusInput",
    "jobs.result": "JobResultInput",
    "jobs.cancel": "JobCancelInput",
}
PAYLOAD_IDS = {
    "NoPayload": f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload",
    "JobHandle": f"{JOB_ID}#/$defs/JobHandle",
    "JobResult": f"{TOOLS_ID}#/$defs/JobResult",
    "JobStatusPayload": f"{TOOLS_ID}#/$defs/JobStatusPayload",
}
ANNOTATIONS = ("read_only", "destructive", "idempotent", "open_world")


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/jobs/tools.schema.json").read_text())


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _descriptor_table() -> dict[str, dict[str, str]]:
    """data-model.md's descriptor table, as each tool's column by the row's field name, backticks removed."""
    text = DATA_MODEL.read_text()
    section = text.split("### Tool descriptors", 1)[1].split("\n#", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    header, *body = ([cell.strip().strip("`") for cell in row.strip("|").split("|")] for row in rows)
    tools = header[1:]
    return {tool: {row[0]: row[1 + index] for row in body} for index, tool in enumerate(tools)}


def _expected_descriptor(column: dict[str, str], name: str) -> dict[str, Any]:
    """The descriptor a column of data-model.md's table names. A phase cell leads with its number; absent means
    the field is left out."""
    phase = re.match(r"[0-9]+", column["phase"])
    assert phase is not None, column["phase"]
    expected: dict[str, Any] = {
        "name": name,
        "title": column["title"],
        "description": column["description"],
        "access": column["access"],
        "stage_gate_class": column["stage_gate_class"],
        "execution_mode": column["execution_mode"],
        "phase": int(phase.group()),
        "annotations": {field: column[field] == "true" for field in ANNOTATIONS},
    }
    for optional in ("idempotency_key", "flag"):
        if column[optional] != "absent":
            expected[optional] = column[optional]
    if column.get("v8_layout") == "true":
        expected["v8_layout"] = True
    return expected


def test_the_tools_contract_is_provisional() -> None:
    schema = _schema()

    assert (schema["$id"], schema["x-status"]) == (TOOLS_ID, "provisional")


def test_the_registry_has_one_entry_per_jobs_tool_each_with_its_own_schemas() -> None:
    schema = _schema()
    # the descriptor each `const ...: Tool.Descriptor.ToolDescriptor` of the TypeSpec source names
    declared = re.findall(r'\bname:\s*"(jobs\.[a-z_]+)"', TYPESPEC.read_text(encoding="utf-8"))
    entries = {name: entry for name, entry in _entries().items() if name.startswith("jobs.")}

    assert declared and sorted(entries) == sorted(declared)
    for name, entry in entries.items():
        assert entry["input"]["id"].removeprefix(f"{TOOLS_ID}#/$defs/") in schema["$defs"]
        assert entry["input"]["version"] == schema["x-version"]
        assert (entry["input_schema"], entry["output_schema"]) == (
            f"{name}.input.schema.json",
            f"{name}.output.schema.json",
        )
        assert (TOOLS / entry["input_schema"]).is_file()
        assert (TOOLS / entry["output_schema"]).is_file()


@pytest.mark.parametrize("name", NAMES)
def test_each_descriptor_equals_data_models_table(name: str) -> None:
    column = _descriptor_table()[name]
    entry = _entries()[name]

    assert entry["descriptor"] == _expected_descriptor(column, name)
    assert entry["input"]["id"] == f"{TOOLS_ID}#/$defs/{column['input contract']}"
    assert entry["payload"]["id"] == PAYLOAD_IDS[column["payload contract"]]


def test_jobs_start_waits_for_phase_4_and_the_id_tools_ship_in_phase_3() -> None:
    # Critique C10, lead decision LD2: jobs.start lands with the first registered kind.
    phases = {name: _entries()[name]["descriptor"]["phase"] for name in NAMES}

    assert phases == {"jobs.start": 4, "jobs.status": 3, "jobs.result": 3, "jobs.cancel": 3}


@pytest.fixture(scope="module")
def compiler_extensions() -> dict[str, list[str]]:
    """The @extension keys the TypeSpec compiler reads on each declaration, by $id, once per decorator."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not found: the TypeSpec compiler needs Node.js")
    result = subprocess.run(
        [node, "scripts/declarations.mjs", "main.tsp"],
        cwd=REPO_ROOT / "contracts",
        capture_output=True,
        text=True,
        check=True,
    )
    return {entry["id"]: entry["extensions"] for entry in json.loads(result.stdout)["declarations"]}


def test_only_jobs_start_sits_behind_a_flag_and_it_is_one_flags_json_defines() -> None:
    # Spec 014, FR-035 supersedes spec 004's table: jobs.start waits behind the jobs-start flag, off by default.
    flags = {name: _entries()[name]["descriptor"].get("flag") for name in NAMES}

    assert flags == {
        "jobs.start": "jobs-start",
        "jobs.status": None,
        "jobs.result": None,
        "jobs.cancel": None,
    }
    assert "jobs-start" in defined_flags(FLAGS_FILE)


@pytest.mark.parametrize("name", NAMES)
def test_each_input_model_carries_exactly_one_descriptor_and_one_payload(
    name: str, compiler_extensions: dict[str, list[str]]
) -> None:
    # Analyze T4: each id tool has its own input anchor, so no x-tool or x-tool-payload is shared. The normaliser
    # lifts both out of the published schema; the compiler's own count of them is what is checked.
    extensions = compiler_extensions[f"{CONTRACTS}jobs/tools/{INPUT_MODELS[name]}.json"]
    lifted = [
        entry for entry in _entries().values() if entry["input"]["id"].endswith(f"/{INPUT_MODELS[name]}")
    ]

    assert extensions.count("x-tool") == 1
    assert extensions.count("x-tool-payload") == 1
    assert [entry["descriptor"]["name"] for entry in lifted] == [name]
    assert "x-tool" not in _schema()["$defs"][INPUT_MODELS[name]]


@pytest.mark.parametrize("name", NAMES)
def test_each_descriptor_passes_spec_011s_descriptor_check(name: str) -> None:
    entry = _entries()[name]
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema.get("properties", {})),
        entry["payload"]["id"],
    )

    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


@pytest.mark.parametrize("name", ["jobs.status", "jobs.result", "jobs.cancel"])
def test_an_id_tool_takes_only_a_job_id(name: str) -> None:
    schema_id = f"{TOOLS_ID}#/$defs/{INPUT_MODELS[name]}"

    assert violations(schema_id, {"job_id": "job-01"}) == []
    assert [found.pointer for found in violations(schema_id, {"job_id": "job-01", "kind": "x"})] == [""]
    assert [found.pointer for found in violations(schema_id, {"job_id": "-job"})] == ["/job_id"]


def test_a_start_without_an_idempotency_key_validates() -> None:
    instance = {"kind": "collision/sweep", "arguments": {"step_mm": 0.5}}

    assert violations(f"{TOOLS_ID}#/$defs/JobStartInput", instance) == []
    assert JobStartInput.model_validate(instance).idempotency_key is None


@pytest.mark.parametrize("key", ["", "-leading-dash", "has space", "k" * 129, "slash/inside"])
def test_a_start_refuses_an_idempotency_key_outside_its_pattern(key: str) -> None:
    # FR-026: the key is the job contract's IdempotencyKey, checked through the published schema.
    instance = {"kind": "collision/sweep", "arguments": {}, "idempotency_key": key}

    found = violations(f"{TOOLS_ID}#/$defs/JobStartInput", instance)

    assert {violation.pointer for violation in found} == {"/idempotency_key"}
    assert all(violation.schema_path.startswith(f"{JOB_ID}#/$defs/IdempotencyKey/") for violation in found)
    with pytest.raises(ValidationError):
        JobStartInput.model_validate(instance)
