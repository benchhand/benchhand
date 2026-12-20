# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The descriptor checks of spec 011 (data-model.md, "Tool descriptor", "Checks, beyond what the schema can
say"). The generator and the registry both call ``check_descriptors``. Each failure is a ``Finding`` that names
the tool in its message and its ``subject``.

An MCP tool is a descriptor whose access is ``read`` or ``write``; an admin descriptor is never one (FR-007), so
an admin name that equals an MCP tool's is refused apart from a plain duplicate. The set of defined flags comes
from the caller, because benchhand-core never evaluates or locates a flag (research R15); ``defined_flags`` reads
the keys of a flags.yaml for a caller that has the file."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    StageGateClass,
    ToolDescriptor,
)

from benchhand_core.record.finding import Finding, error


@dataclass(frozen=True)
class DeclaredTool:
    """A descriptor with the parts of its tool that the checks read."""

    descriptor: ToolDescriptor
    source: str
    """The project-relative file that declares the tool; its findings point there."""
    input_fields: Collection[str]
    """The names of the properties of the tool's input contract."""
    payload: str | None
    """The payload contract the tool names, or None when it names none."""


def defined_flags(path: Path) -> frozenset[str]:
    """The keys of the ``flags`` mapping in the flagd flag-definition file at ``path``."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return frozenset(document["flags"])


def check_descriptors(tools: Iterable[DeclaredTool], flags: Collection[str]) -> list[Finding]:
    """Every finding of the descriptor checks over ``tools``, against the flag names ``flags`` defines."""
    declared = list(tools)
    findings = list(_name_findings(declared))
    for tool in declared:
        findings.extend(_tool_findings(tool, flags))
    return findings


def _is(member: Enum, expected: Enum) -> bool:
    """Whether ``member`` is ``expected``, by value: the generator checks descriptors built from the models it
    has just generated, whose enum classes differ from the ones imported here."""
    return member.value == expected.value


def _refusal(tool: DeclaredTool, code: str, message: str) -> Finding:
    name = tool.descriptor.name
    return error(code, tool.source, f"tool {name}: {message}", subject=name)


def _name_findings(tools: list[DeclaredTool]) -> Iterator[Finding]:
    counts = Counter(tool.descriptor.name for tool in tools)
    mcp_names = {tool.descriptor.name for tool in tools if not _is(tool.descriptor.access, Access.admin)}
    clashes = {
        tool.descriptor.name for tool in tools if _is(tool.descriptor.access, Access.admin)
    } & mcp_names
    for tool in tools:
        if _is(tool.descriptor.access, Access.admin) and tool.descriptor.name in clashes:
            yield _refusal(tool, "tool.admin_name_is_mcp", "an admin command's name equals an MCP tool's")
    for name in sorted(n for n, count in counts.items() if count > 1 and n not in clashes):
        first = next(tool for tool in tools if tool.descriptor.name == name)
        yield _refusal(first, "tool.name_duplicate", f"{counts[name]} descriptors share this name")


KERNEL_TOOLS_FLAG = "kernel-tools"
"""The flag every ``model.*`` tool carries until spec 016's end-to-end build passes (spec 016, research R12). The
check below goes with the flag."""


def _tool_findings(tool: DeclaredTool, flags: Collection[str]) -> Iterator[Finding]:
    yield from _hint_findings(tool)
    yield from _key_findings(tool)
    descriptor = tool.descriptor
    if descriptor.flag is not None and descriptor.flag not in flags:
        yield _refusal(tool, "tool.flag_unknown", f"flag {descriptor.flag} is not defined in flags.yaml")
    if descriptor.name.startswith("model.") and descriptor.flag != KERNEL_TOOLS_FLAG:
        yield _refusal(
            tool, "tool.kernel_flag_missing", f"a model.* tool carries the flag {KERNEL_TOOLS_FLAG}"
        )
    if not tool.payload:
        yield _refusal(tool, "tool.payload_missing", "it names no payload contract")


def _hint_findings(tool: DeclaredTool) -> Iterator[Finding]:
    descriptor = tool.descriptor
    hints = descriptor.annotations
    if _is(descriptor.access, Access.read):
        if not hints.read_only:
            yield _refusal(tool, "tool.read_not_read_only", "a read tool must be read-only")
        if hints.destructive:
            yield _refusal(tool, "tool.read_destructive", "a read tool must not be destructive")
        if not hints.idempotent:
            yield _refusal(tool, "tool.read_not_idempotent", "a read tool must be idempotent")
        if not _is(descriptor.stage_gate_class, StageGateClass.none):
            yield _refusal(
                tool,
                "tool.read_class_not_none",
                f"a read tool has class none, not {descriptor.stage_gate_class.value}",
            )
    elif _is(descriptor.access, Access.write) and hints.read_only:
        yield _refusal(tool, "tool.write_read_only", "a write tool must not be read-only")


def _key_findings(tool: DeclaredTool) -> Iterator[Finding]:
    key = tool.descriptor.idempotency_key
    if key is not None and key not in tool.input_fields:
        yield _refusal(
            tool, "tool.key_field_missing", f"idempotency key {key} is not a field of its input contract"
        )
