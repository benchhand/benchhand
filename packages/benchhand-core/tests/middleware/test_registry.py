# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime registry of spec 011 (FR-001, FR-007, FR-013, FR-064, SC-001): bodies bind to descriptors, a view
per surface, flags, the descriptor checks at load, and the bundled schemas."""

from __future__ import annotations

import json
from importlib.resources.abc import Traversable
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.middleware import (
    CallState,
    Envelope,
    RegistryRefused,
    Surface,
    ToolRegistry,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import BODY_WITHOUT_DESCRIPTOR, ENTRY_WITHOUT_BODY, REGISTRY_FOLDER
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from repo_support import CHECKOUT

from .conftest import tool_descriptor, write_registry

FLAG = "example-flag"
SHIPPED_FLAGS = CHECKOUT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json"


def body(call: CallState) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


def entry_names(folder: Traversable) -> list[str]:
    return [
        entry["descriptor"]["name"] for entry in json.loads((folder / "registry.json").read_text())["tools"]
    ]


def load(folder: Path, *extra: str, enabled: frozenset[str] = frozenset()) -> ToolRegistry:
    """The registry in ``folder`` with a body bound to each of its entries and to each of ``extra``."""
    names = [*entry_names(folder), *extra]
    return ToolRegistry.load(
        dict.fromkeys(names, body), defined_flags={FLAG}, enabled_flags=enabled, folder=folder
    )


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return write_registry(
        tmp_path / "tools",
        tool_descriptor("policy.get"),
        tool_descriptor("policy.set", Access.admin),
        tool_descriptor("record.write", Access.write),
        tool_descriptor("flagged.tool", flag=FLAG),
    )


def test_a_body_without_a_descriptor_is_refused_with_a_finding_that_names_the_tool(folder: Path) -> None:
    with pytest.raises(RegistryRefused) as refused:
        load(folder, "ghost.tool")

    assert [(f.code, f.subject) for f in refused.value.findings] == [(BODY_WITHOUT_DESCRIPTOR, "ghost.tool")]
    assert "ghost.tool" in refused.value.findings[0].message


def test_the_mcp_and_debug_views_leave_out_admin_and_the_cli_view_keeps_it(folder: Path) -> None:
    registry = load(folder)

    assert sorted(registry.view(Surface.mcp)) == ["policy.get", "record.write"]
    assert sorted(registry.view(Surface.debug)) == ["policy.get", "record.write"]
    assert sorted(registry.view(Surface.cli)) == ["policy.get", "policy.set", "record.write"]


def test_a_tool_with_its_flag_off_is_in_no_view(folder: Path) -> None:
    off = load(folder)
    on = load(folder, enabled=frozenset({FLAG}))

    for surface in Surface:
        assert "flagged.tool" not in off.view(surface)
        assert "flagged.tool" in on.view(surface)


def test_an_entry_with_no_body_is_refused_with_a_finding_that_names_the_tool(folder: Path) -> None:
    bodies = dict.fromkeys(["policy.get", "policy.set", "record.write"], body)

    with pytest.raises(RegistryRefused) as refused:
        ToolRegistry.load(bodies, defined_flags={FLAG}, enabled_flags=frozenset({FLAG}), folder=folder)

    assert [(f.code, f.subject) for f in refused.value.findings] == [(ENTRY_WITHOUT_BODY, "flagged.tool")]
    assert "flagged.tool" in refused.value.findings[0].message


def test_the_chain_set_binds_each_body_to_its_descriptor(folder: Path) -> None:
    tool = load(folder)._tools_for_chain()["policy.get"]  # noqa: SLF001

    assert tool.body is body
    assert tool.descriptor == tool_descriptor("policy.get")


def test_the_view_holds_descriptors_and_no_body(folder: Path) -> None:
    descriptor = load(folder, "policy.get").view(Surface.mcp)["policy.get"]

    assert descriptor == tool_descriptor("policy.get")
    assert not hasattr(descriptor, "body")


def test_a_registry_failing_a_descriptor_check_is_refused_at_load(tmp_path: Path) -> None:
    broken = tool_descriptor("record.read")
    broken.annotations.destructive = True
    unknown_flag = tool_descriptor("flagged.tool", flag="no-such-flag")
    folder = write_registry(tmp_path / "tools", broken, unknown_flag)

    with pytest.raises(RegistryRefused) as refused:
        load(folder)

    found = [(f.code, f.subject, f.path) for f in refused.value.findings]
    assert found == [
        ("tool.read_destructive", "record.read", "registry.json"),
        ("tool.flag_unknown", "flagged.tool", "registry.json"),
    ]


def test_the_key_field_check_reads_the_bundled_input_schema(tmp_path: Path) -> None:
    keyed = tool_descriptor("record.write", Access.write)
    keyed.idempotency_key = "value"
    missing = tool_descriptor("record.patch", Access.write)
    missing.idempotency_key = "absent"
    folder = write_registry(tmp_path / "tools", keyed, missing)

    with pytest.raises(RegistryRefused) as refused:
        load(folder)

    assert [(f.code, f.subject) for f in refused.value.findings] == [
        ("tool.key_field_missing", "record.patch")
    ]


def test_the_schemas_are_the_bundles_and_the_entry_contracts(folder: Path) -> None:
    schemas = load(folder).schemas("policy.get")

    assert schemas.input_schema["$id"].endswith("tools/policy.get.input.schema.json")
    assert schemas.output_schema["$id"].endswith("tools/policy.get.output.schema.json")
    assert schemas.input.id.endswith("#/$defs/NoArguments")
    assert schemas.payload.id.endswith("#/$defs/NoPayload")


def test_a_caller_changes_nothing_the_registry_holds(folder: Path) -> None:
    registry = load(folder)

    registry.view(Surface.mcp)["policy.get"].title = "changed"
    registry.view(Surface.mcp).clear()
    schemas = registry.schemas("policy.get")
    version = schemas.input.version
    schemas.input_schema["properties"]["value"] = "changed"
    schemas.input.version = "9.9.9"

    assert registry.view(Surface.mcp)["policy.get"] == tool_descriptor("policy.get")
    again = registry.schemas("policy.get")
    assert again.input_schema["properties"] == {"value": {}}
    assert again.input.version == version


def test_the_bodies_mapping_given_at_load_can_change_after(folder: Path) -> None:
    bodies = dict.fromkeys(entry_names(folder), body)
    registry = ToolRegistry.load(bodies, defined_flags={FLAG}, enabled_flags=frozenset(), folder=folder)

    bodies.clear()

    assert sorted(registry.view(Surface.mcp)) == ["policy.get", "record.write"]


def test_the_shipped_registry_loads() -> None:
    names = entry_names(REGISTRY_FOLDER)
    flags = defined_flags(SHIPPED_FLAGS)
    registry = ToolRegistry.load(
        dict.fromkeys(names, body), defined_flags=flags, enabled_flags=flags, folder=REGISTRY_FOLDER
    )

    assert sorted(registry.view(Surface.cli)) == sorted(names)
