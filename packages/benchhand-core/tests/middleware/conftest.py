# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts import schema_at, violations
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID
from benchhand_contracts.models.common.finding_schema import Finding
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.middleware.registry import ToolSchemas

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
FINDING_ID = f"{CONTRACTS}common/finding.schema.json"
NO_ARGUMENTS_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoArguments"
NO_PAYLOAD_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"


def open_output_schema(name: str) -> dict[str, Any]:
    """A stand-in bundled output schema that every envelope passes."""
    return {"$id": f"{CONTRACTS}tools/{name}.output.schema.json", "properties": {"payload": {}}}


def no_argument_schemas(name: str) -> ToolSchemas:
    """The schemas of a tool ``name`` whose input contract is ``NoArguments``, so ``{}`` passes validation, with
    an output schema every envelope passes."""
    return ToolSchemas(
        input=ContractReference.model_validate({"id": NO_ARGUMENTS_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
        input_schema=schema_at(NO_ARGUMENTS_ID),
        output_schema=open_output_schema(name),
    )


def assert_findings_match_contract(found: Sequence[Finding]) -> None:
    """Each of ``found``, serialized as the chain sends it, matches common/finding.schema.json."""
    assert found
    for finding in found:
        assert violations(FINDING_ID, finding.model_dump(mode="json", exclude_unset=True)) == []


def encoded(arguments: Any) -> bytes:
    """The raw argument bytes an edge hands ``Chain.call`` for ``arguments``."""
    return json.dumps(arguments).encode("utf-8")


def tool_descriptor(name: str, access: Access = Access.read, flag: str | None = None) -> ToolDescriptor:
    """A descriptor that passes the descriptor checks for ``access``."""
    read = access is Access.read
    return ToolDescriptor(
        name=name,
        title=name,
        description=f"The tool {name}.",
        access=access,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        flag=flag,
        annotations=ToolAnnotations(read_only=read, destructive=False, idempotent=True, open_world=False),
    )


def write_registry(folder: Path, *descriptors: ToolDescriptor) -> Path:
    """A generated-registry folder: ``registry.json`` with one entry per descriptor, and each entry's bundled
    input and output schemas beside it. The entries name the ``NoArguments`` and ``NoPayload`` contracts; the
    bundled input schema has one property, ``value``, for the key field check, and every envelope passes the
    output schema. Each bundle's ``$id`` and header match its entry, so the integrity checks at load pass."""
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for descriptor in descriptors:
        name = descriptor.name
        entries.append(
            {
                "descriptor": descriptor.model_dump(mode="json", exclude_none=True),
                "input": {"id": NO_ARGUMENTS_ID, "version": "0.1.0"},
                "payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
                "input_schema": f"{name}.input.schema.json",
                "output_schema": f"{name}.output.schema.json",
            }
        )
        input_schema = {
            "$id": f"{CONTRACTS}tools/{name}.input.schema.json",
            "x-version": "0.1.0",
            "x-contract": {"id": NO_ARGUMENTS_ID, "version": "0.1.0"},
            "properties": {"value": {}},
        }
        output_schema = open_output_schema(name) | {
            "x-version": "0.1.0",
            "x-contract": {"id": ENVELOPE_SCHEMA_ID, "version": schema_at(ENVELOPE_SCHEMA_ID)["x-version"]},
            "x-payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
        }
        (folder / f"{name}.input.schema.json").write_text(json.dumps(input_schema))
        (folder / f"{name}.output.schema.json").write_text(json.dumps(output_schema))
    (folder / "registry.json").write_text(json.dumps({"tools": entries}))
    return folder
