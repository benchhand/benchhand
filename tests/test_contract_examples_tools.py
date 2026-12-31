# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every tool a published contract example names is a tool the shipped registry holds (bead bhn-frwtm).

An example that names a retired tool, such as ``collision.sweep``, teaches an agent to call a tool the server answers
with ``chain.dispatch.unknown_tool``. The guard reads the structured examples of every contract, takes each tool name
from the fields that hold one, and checks it against the registries the wheel ships. The unknown-tool example names
no tool at all: it sets ``unknown_tool: true``, so it has nothing to check."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import benchhand_contracts
import pytest

PACKAGE = Path(benchhand_contracts.__file__).parent
EXAMPLES = PACKAGE / "examples"
TOOL_FIELD = "tool"
"""The field that names a tool in an envelope's next action, a stamp, an audit entry, a job's start, a retrieved part
and a recovery action. A process contract also has a ``tool`` field, for the punch or the hex key of a workshop."""
TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
"""The name of a benchhand tool: ToolName's pattern with a namespace, as every registered name has. It tells a
benchhand tool from a workshop tool such as ``punch`` or ``M3 heat-set tip``."""


def _registered(folder: str) -> set[str]:
    registry = json.loads((PACKAGE / folder / "registry.json").read_text(encoding="utf-8"))
    return {entry["descriptor"]["name"] for entry in registry["tools"]}


SHIPPED = _registered("tools")
INTERNAL = _registered("internal_tools")
"""The private descriptors of a build's child jobs, ``kernel.build_parts`` and ``kernel.build_assemble``. They ship
beside the registry and an agent never lists them, but a job's journal entry names them."""


def _names(node: Any) -> list[str]:
    """Each tool name under ``node``: the value of a ``tool`` field, and the ``name`` of a tool descriptor, which is
    the object with a ``stage_gate_class`` beside its ``name``; a physical tool, such as a hex key, has none."""
    if isinstance(node, list):
        return [name for item in node for name in _names(item)]
    if not isinstance(node, dict):
        return []
    found = [value for key, value in node.items() if key == TOOL_FIELD and isinstance(value, str)]
    if isinstance(node.get("name"), str) and "stage_gate_class" in node:
        found.append(node["name"])
    found = [name for name in found if TOOL_NAME.fullmatch(name)]
    return found + [name for value in node.values() for name in _names(value)]


def _example_names() -> list[tuple[str, str]]:
    """The ``(example file, tool name)`` pairs of every published example, each once."""
    pairs: set[tuple[str, str]] = set()
    for path in sorted(EXAMPLES.rglob("*.examples.json")):
        cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
        pairs.update(
            (str(path.relative_to(EXAMPLES)), name) for case in cases for name in _names(case["valid"])
        )
    return sorted(pairs)


def _own_tool_kinds() -> list[str]:
    schema = json.loads((PACKAGE / "schemas" / "jobs" / "job.schema.json").read_text(encoding="utf-8"))
    return list(schema["$defs"]["OwnToolJobKind"]["enum"])


def test_every_registered_name_has_a_namespace() -> None:
    """The guard skips a ``tool`` value with no dot, a workshop tool, so a registered name without one would hide."""
    assert [name for name in SHIPPED | INTERNAL if not TOOL_NAME.fullmatch(name)] == []


def test_the_examples_name_tools() -> None:
    names = {name for _, name in _example_names()}

    assert {"model.build", "jobs.status", "version.save", "env.doctor"} <= names


@pytest.mark.parametrize(("example", "tool"), _example_names(), ids=lambda value: str(value))
def test_an_example_names_a_tool_the_shipped_registry_holds(example: str, tool: str) -> None:
    assert tool in SHIPPED | INTERNAL, f"{example} names {tool}, which no shipped registry holds"


def test_the_unknown_tool_audit_example_names_no_tool() -> None:
    cases = json.loads((EXAMPLES / "tool" / "audit.examples.json").read_text(encoding="utf-8"))["cases"]
    entries = [entry for case in cases for entry in case["valid"] if entry.get("unknown_tool") is True]

    assert entries
    assert [_names(entry) for entry in entries] == [[] for _ in entries]


def test_an_own_tool_job_kind_reads_as_a_tool_the_registry_holds() -> None:
    """The tool of a kind is the kind with ``/`` read as ``.``, and ``jobs.start`` refuses the kind with a next action
    that calls it."""
    assert [kind for kind in _own_tool_kinds() if kind.replace("/", ".") not in SHIPPED | INTERNAL] == []
