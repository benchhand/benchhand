# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The descriptor checks of spec 011 (data-model.md, "Tool descriptor"): each check refuses its case with a
finding that names the tool, and a valid read, write and admin descriptor pass. The two descriptors of spec 010's
provider CLI mount pass, with the values its data-model.md records."""

from __future__ import annotations

import dataclasses
import importlib.util
import itertools
import json
import re
import sys
import uuid
from importlib.resources import files
from pathlib import Path
from typing import Any, TypedDict, Unpack

import pytest
from benchhand_contracts.models.tool import descriptor_schema
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    BenchhandToolDescriptorProvisional,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
)
from benchhand_core.middleware.descriptors import DeclaredTool, check_descriptors, defined_flags

FLAGS = frozenset({"record-migration"})
REPO_ROOT = Path(__file__).resolve().parents[4]


class Changes(TypedDict, total=False):
    """What a case changes from the valid tool of its access."""

    stage_gate_class: StageGateClass
    read_only: bool
    destructive: bool
    idempotent: bool
    idempotency_key: str
    flag: str
    input_fields: frozenset[str]
    payload: str | None


def declared(
    name: str = "example.tool", access: Access = Access.read, **changes: Unpack[Changes]
) -> DeclaredTool:
    """A synthetic tool whose hints are what its access requires, except where ``changes`` say otherwise."""
    is_read = access is Access.read
    descriptor = BenchhandToolDescriptorProvisional(
        name=name,
        title="Example",
        description="Does one thing, given a part.",
        access=access,
        stage_gate_class=changes.get("stage_gate_class", StageGateClass.none),
        execution_mode=ExecutionMode.sync,
        idempotency_key=changes.get("idempotency_key"),
        phase=1,
        flag=changes.get("flag"),
        annotations=ToolAnnotations(
            read_only=changes.get("read_only", is_read),
            destructive=changes.get("destructive", False),
            idempotent=changes.get("idempotent", is_read),
            open_world=False,
        ),
    )
    return DeclaredTool(
        descriptor=descriptor,
        source=f"contracts/tool/{name}.tsp",
        input_fields=changes.get("input_fields", frozenset({"part"})),
        payload=changes["payload"] if "payload" in changes else "tool/example-payload",
    )


def refusals(*tools: DeclaredTool) -> list[tuple[str, str | None]]:
    """Each finding of the check as (code, subject)."""
    return [(f.code, f.subject) for f in check_descriptors(tools, FLAGS)]


def test_a_valid_read_write_and_admin_descriptor_pass() -> None:
    tools = (
        declared("flow.guide"),
        declared("record.write", Access.write, stage_gate_class=StageGateClass.seal, idempotency_key="part"),
        declared("policy.set", Access.admin, flag="record-migration"),
    )
    assert check_descriptors(tools, FLAGS) == []


def test_two_descriptors_with_one_name_are_refused() -> None:
    findings = check_descriptors([declared("flow.guide"), declared("flow.guide")], FLAGS)
    assert [(f.code, f.subject) for f in findings] == [("tool.name_duplicate", "flow.guide")]
    assert "flow.guide" in findings[0].message


def test_an_admin_name_equal_to_an_mcp_tools_name_is_refused() -> None:
    admin = declared("policy.get", Access.admin)
    assert refusals(declared("policy.get"), admin) == [("tool.admin_name_is_mcp", "policy.get")]


def test_a_read_tool_marked_destructive_is_refused() -> None:
    assert refusals(declared("flow.guide", destructive=True)) == [("tool.read_destructive", "flow.guide")]


def test_a_read_tool_that_is_not_read_only_is_refused() -> None:
    assert refusals(declared("flow.guide", read_only=False)) == [("tool.read_not_read_only", "flow.guide")]


def test_a_read_tool_that_is_not_idempotent_is_refused() -> None:
    assert refusals(declared("flow.guide", idempotent=False)) == [("tool.read_not_idempotent", "flow.guide")]


def test_a_write_tool_marked_read_only_is_refused() -> None:
    assert refusals(declared("record.write", Access.write, read_only=True)) == [
        ("tool.write_read_only", "record.write")
    ]


def test_a_read_tool_of_class_release_is_refused() -> None:
    assert refusals(declared("flow.guide", stage_gate_class=StageGateClass.release)) == [
        ("tool.read_class_not_none", "flow.guide")
    ]


def test_an_idempotency_key_naming_a_missing_input_field_is_refused() -> None:
    tool = declared(
        "record.write",
        Access.write,
        idempotency_key="request_id",  # gitleaks:allow (an input field name)
    )
    findings = check_descriptors([tool], FLAGS)
    assert [(f.code, f.subject) for f in findings] == [("tool.key_field_missing", "record.write")]
    assert "request_id" in findings[0].message


def test_an_unknown_flag_is_refused() -> None:
    assert refusals(declared("flow.guide", flag="no-such-flag")) == [("tool.flag_unknown", "flow.guide")]


def test_a_tool_that_names_no_payload_contract_is_refused() -> None:
    assert refusals(declared("flow.guide", payload=None)) == [("tool.payload_missing", "flow.guide")]


def test_every_failure_of_a_tool_is_reported_and_points_at_its_source() -> None:
    tool = declared("flow.guide", destructive=True, flag="no-such-flag", payload=None)
    findings = check_descriptors([tool], FLAGS)
    assert sorted(f.code for f in findings) == [
        "tool.flag_unknown",
        "tool.payload_missing",
        "tool.read_destructive",
    ]
    assert {f.path for f in findings} == {"contracts/tool/flow.guide.tsp"}
    assert {f.severity.value for f in findings} == {"error"}


def test_defined_flags_reads_the_keys_of_flags_yaml() -> None:
    flags = defined_flags(REPO_ROOT / "packages/benchhand/src/benchhand/flags.yaml")
    assert "record-migration" in flags
    assert check_descriptors([declared(flag="record-migration")], flags) == []


def _separate_copy(tool: DeclaredTool, monkeypatch: pytest.MonkeyPatch) -> DeclaredTool:
    """``tool`` with its descriptor rebuilt from a second, separately imported copy of the generated module, as
    the generator builds it from the models of its own run: every enum class differs from the committed one."""
    path = Path(descriptor_schema.__file__)
    name = f"descriptor_schema_copy_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)  # pydantic resolves the annotations in the module
    spec.loader.exec_module(module)
    descriptor = module.BenchhandToolDescriptorProvisional.model_validate(
        tool.descriptor.model_dump(mode="json")
    )
    assert type(descriptor.access) is not Access
    return dataclasses.replace(tool, descriptor=descriptor)


@pytest.mark.parametrize(
    ("tools", "expected"),
    [
        ([declared("flow.guide", destructive=True)], [("tool.read_destructive", "flow.guide")]),
        ([declared("flow.guide", read_only=False)], [("tool.read_not_read_only", "flow.guide")]),
        ([declared("flow.guide", idempotent=False)], [("tool.read_not_idempotent", "flow.guide")]),
        (
            [declared("flow.guide", stage_gate_class=StageGateClass.release)],
            [("tool.read_class_not_none", "flow.guide")],
        ),
        (
            [declared("record.write", Access.write, read_only=True)],
            [("tool.write_read_only", "record.write")],
        ),
        (
            [declared("policy.get"), declared("policy.get", Access.admin)],
            [("tool.admin_name_is_mcp", "policy.get")],
        ),
    ],
)
def test_a_descriptor_from_another_copy_of_the_models_is_checked_by_value(
    tools: list[DeclaredTool], expected: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert refusals(*[_separate_copy(tool, monkeypatch) for tool in tools]) == expected


# The two descriptors of spec 010's provider CLI mount, as the generated registry holds them.

TOOLS = files("benchhand_contracts") / "tools"
MOUNT_TABLE = REPO_ROOT / "specs/010-provider-runtime/data-model.md"
MOUNT_TOOLS = ("provider.cli", "provider.cli_admin")
CLI_RUN_RESULT = (
    "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json#/$defs/CliRunResult"
)


def _registry_entry(name: str) -> dict[str, Any]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    (entry,) = (entry for entry in registry["tools"] if entry["descriptor"]["name"] == name)
    return entry


def _mount_table() -> dict[str, dict[str, str]]:
    """Each cell of data-model.md's descriptor table of the mount, by tool name and then by row label."""
    lines = MOUNT_TABLE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Field | `provider.cli`"))
    header = re.findall(r"`([a-z_.]+)` \(on", lines[start])
    table: dict[str, dict[str, str]] = {name: {} for name in header}
    for line in itertools.takewhile(lambda line: line.startswith("|"), lines[start + 2 :]):
        label, *cells = (cell.strip() for cell in line.strip("|").split(" | "))
        for name, cell in zip(header, cells, strict=True):
            table[name][label.strip("`")] = cell
    return table


def _hints(cell: str) -> dict[str, bool]:
    """``read_only` true, `destructive` false, ...`` as the annotations object."""
    pairs = [re.fullmatch(r"`([a-z_]+)` (true|false)", part.strip()) for part in cell.split(",")]
    assert all(pairs), f"an annotations cell that isn't `<hint>` true|false pairs: {cell}"
    return {match[1]: match[2] == "true" for match in pairs if match is not None}


def test_the_mount_descriptors_pass_the_descriptor_check() -> None:
    tools = []
    for name in MOUNT_TOOLS:
        entry = _registry_entry(name)
        schema = json.loads((TOOLS / entry["input_schema"]).read_text())
        descriptor = BenchhandToolDescriptorProvisional.model_validate(entry["descriptor"])
        tools.append(
            DeclaredTool(
                descriptor, entry["input_schema"], list(schema["properties"]), entry["payload"]["id"]
            )
        )

    assert (
        check_descriptors(tools, defined_flags(REPO_ROOT / "packages/benchhand/src/benchhand/flags.yaml"))
        == []
    )


@pytest.mark.parametrize("name", MOUNT_TOOLS)
def test_a_mount_descriptor_has_the_values_of_data_model_md(name: str) -> None:
    entry = _registry_entry(name)
    descriptor = entry["descriptor"]
    spec = _mount_table()[name]

    assert descriptor["annotations"] == _hints(spec["annotations"])
    assert (descriptor["title"], descriptor["description"]) == (spec["title"], spec["description"])
    for field in ("access", "stage_gate_class", "execution_mode"):
        assert f"`{descriptor[field]}`" == spec[field]
    assert str(descriptor["phase"]) == spec["phase"]
    assert (spec["idempotency_key"], spec["flag"]) == ("none", "none")
    assert {"idempotency_key", "flag"}.isdisjoint(descriptor)
    cli_command = descriptor.get("cli_command")
    assert spec["cli_command"] == ("none" if cli_command is None else f"`{cli_command}`")
    assert entry["input"]["id"].endswith(
        "/provider/cli.schema.json#/$defs/" + spec["input contract"].strip("`")
    )
    assert (spec["payload contract"], entry["payload"]["id"]) == (
        "`Provider.Protocol.CliRunResult`",
        CLI_RUN_RESULT,
    )
