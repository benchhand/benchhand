# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every tool and job kind that a published contract example names is one the shipped server runs (bead bhn-frwtm).

An example that names a retired tool, such as ``collision.sweep``, teaches an agent to call a tool the server answers
with ``chain.dispatch.unknown_tool``. The guard walks every ``examples`` list of every published schema, nested ones
included, against the schema that governs it, so a string is a tool name because its schema is ``ToolName``, whatever
it looks like. It checks each name against the registries the wheel ships. The unknown-tool audit example names no
tool at all: it sets ``unknown_tool: true``, so it has nothing to check.

A job's journal entry and a job's handle are held to more than a registered name. A name in the registry is no proof
that the server can produce the record: ``jobs.start`` is in the registry and ships off, and with its flag on the
wiring registers no job kind for it. So each journal entry's tool must be a public tool the shipped flags turn on and
the wiring binds, its kind must be one that tool starts or, for ``jobs.start``, a kind the wiring's registry holds,
and its arguments must be arguments of that tool's input contract. A handle's kind must be a kind the server runs."""

from __future__ import annotations

import json
import posixpath
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import benchhand
import benchhand_contracts
import pytest
import yaml
from benchhand_contracts import violations
from benchhand_core.kernel.jobs import BUILD_TOOL, PARENT_KIND
from benchhand_core.tools.wiring import BODIES
from benchhand_core.tools.wiring.jobs import JOB_KINDS
from contracts_gen.examples import _examples_blocks

PACKAGE = Path(benchhand_contracts.__file__).parent
SCHEMAS = PACKAGE / "schemas"
TOOL_NAME = ("tool/descriptor.schema.json", "/$defs/ToolName")
JOURNAL_ENTRY = ("jobs/job.schema.json", "/$defs/JobJournalEntry")
JOB_HANDLE = ("jobs/job.schema.json", "/$defs/JobHandle")
Ref = tuple[str, str]


def _registered(folder: str) -> set[str]:
    registry = json.loads((PACKAGE / folder / "registry.json").read_text(encoding="utf-8"))
    return {entry["descriptor"]["name"] for entry in registry["tools"]}


SHIPPED = _registered("tools")
INTERNAL = _registered("internal_tools")
"""The private descriptors of a build's child jobs, ``kernel.build_parts`` and ``kernel.build_assemble``. They ship
beside the registry and an agent never lists them. The 0.3.0 server starts no child job."""


def _flags_on() -> set[str]:
    shipped = yaml.safe_load((Path(benchhand.__file__).parent / "flags.yaml").read_text(encoding="utf-8"))
    return {key for key, flag in shipped["flags"].items() if flag["variants"][flag["defaultVariant"]] is True}


def _runnable() -> dict[str, dict[str, Any]]:
    """The input contract of each public tool the shipped server runs: its descriptor's flag is on by default, or it
    has none, and the wiring binds a body for it."""
    registry = json.loads((PACKAGE / "tools" / "registry.json").read_text(encoding="utf-8"))
    on = _flags_on()
    return {
        entry["descriptor"]["name"]: entry["input"]
        for entry in registry["tools"]
        if entry["descriptor"].get("flag") in (None, *on) and entry["descriptor"]["name"] in BODIES
    }


RUNNABLE = _runnable()
STARTS = {BUILD_TOOL: {PARENT_KIND}}
"""The job kinds each own tool starts in this release: ``model.build`` the ``model/build`` parent job. The child kinds
of a build are reserved: nothing in the shipped code starts one."""


@dataclass
class Found:
    """What one example holds, found through the schema that governs it."""

    names: list[str] = field(default_factory=list)
    journal: list[dict[str, Any]] = field(default_factory=list)
    handles: list[dict[str, Any]] = field(default_factory=list)


def _schemas() -> dict[str, Any]:
    return {
        path.relative_to(SCHEMAS).as_posix(): json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(SCHEMAS.rglob("*.schema.json"))
    }


DOCUMENTS = _schemas()


def _at(document: Any, pointer: str) -> Any:
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        document = document[int(key)] if isinstance(document, list) else document[key]
    return document


def _resolve(ref: str, source: str) -> tuple[str, str]:
    """The ``(schema file, pointer)`` that ``ref``, written in the schema file ``source``, names."""
    target, _, pointer = ref.partition("#")
    if not target:
        return source, pointer
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), target)), pointer


def _visit(instance: Any, schema: Any, source: str, found: Found) -> None:
    """Walk ``instance`` down ``schema`` through references, ``allOf``, ``oneOf`` and ``anyOf``, and into the
    properties, items and additional properties that the schema describes."""
    if not isinstance(schema, dict):
        return
    if isinstance(ref := schema.get("$ref"), str):
        target, pointer = _resolve(ref, source)
        _record(instance, (target, pointer), found)
        _visit(instance, _at(DOCUMENTS[target], pointer), target, found)
    for keyword in ("allOf", "oneOf", "anyOf"):
        for branch in schema.get(keyword, []):
            _visit(instance, branch, source, found)
    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        for key, value in instance.items():
            _visit(value, properties.get(key, extra), source, found)
    elif isinstance(instance, list):
        for item in instance:
            _visit(item, schema.get("items"), source, found)


def _record(instance: Any, target: Ref, found: Found) -> None:
    if target == TOOL_NAME and isinstance(instance, str):
        found.names.append(instance)
    elif target == JOURNAL_ENTRY and isinstance(instance, dict) and "owner" in instance:
        found.journal.append(instance)
    elif target == JOB_HANDLE and isinstance(instance, dict) and "owner" not in instance:
        found.handles.append(instance)


def _found() -> Iterator[tuple[str, Found]]:
    """The ``(schema file#pointer, what it holds)`` of each example block of each published schema, once."""
    for name, document in DOCUMENTS.items():
        for pointer, examples in _examples_blocks(document):
            found = Found()
            for example in examples:
                _record(example, (name, pointer), found)
                _visit(example, _at(document, pointer), name, found)
            yield f"{name}#{pointer}", found


FOUND = dict(_found())


def _example_names() -> list[tuple[str, str]]:
    """The ``(example block, tool name)`` pairs of every published example, each once."""
    return sorted({(block, name) for block, found in FOUND.items() for name in found.names})


def _journal_entries() -> list[tuple[str, dict[str, Any]]]:
    return [(block, entry) for block, found in FOUND.items() for entry in found.journal]


def _handles() -> list[tuple[str, dict[str, Any]]]:
    return [(block, handle) for block, found in FOUND.items() for handle in found.handles]


def _own_tool_kinds() -> list[str]:
    schema = DOCUMENTS["jobs/job.schema.json"]
    return list(schema["$defs"]["OwnToolJobKind"]["enum"])


def _runs(kind: str) -> bool:
    """Whether the shipped server runs a job of ``kind``: an own tool that it binds starts it, or the wiring's registry
    for ``jobs.start`` holds it."""
    return any(kind in kinds and tool in RUNNABLE for tool, kinds in STARTS.items()) or (
        JOB_KINDS.get(kind) is not None and "jobs.start" in RUNNABLE
    )


def test_the_examples_name_tools() -> None:
    names = {name for _, name in _example_names()}

    assert {"model.build", "jobs.status", "version.save", "env.doctor"} <= names


def test_the_guard_reads_a_name_by_its_schema_not_by_its_shape() -> None:
    """``ToolName`` admits a name with no dot, and a ``tool`` of a process contract is a workshop tool: the schema that
    governs the value decides which is a tool name."""
    schema = {
        "properties": {
            "tool": {"$ref": "../tool/descriptor.schema.json#/$defs/ToolName"},
            "other": {"type": "string"},
        }
    }
    found = Found()
    _visit({"tool": "flow", "other": "punch"}, schema, "envelope/envelope.schema.json", found)

    assert found.names == ["flow"]
    assert {name for _, name in _example_names()}.isdisjoint(
        {"punch", "clamp", "die", "beam", "M3 heat-set tip"}
    )


@pytest.mark.parametrize(("example", "tool"), _example_names(), ids=lambda value: str(value))
def test_an_example_names_a_tool_the_shipped_registry_holds(example: str, tool: str) -> None:
    assert tool in SHIPPED | INTERNAL, f"{example} names {tool}, which no shipped registry holds"


def test_the_unknown_tool_audit_example_names_no_tool() -> None:
    cases = json.loads((PACKAGE / "examples" / "tool" / "audit.examples.json").read_text(encoding="utf-8"))[
        "cases"
    ]
    entries = [entry for case in cases for entry in case["valid"] if entry.get("unknown_tool") is True]

    assert entries
    assert [entry.get("tool") for entry in entries] == [None for _ in entries]


def test_an_own_tool_job_kind_reads_as_a_tool_the_registry_holds() -> None:
    """The tool of a kind is the kind with ``/`` read as ``.``, and ``jobs.start`` refuses the kind with a next action
    that calls it."""
    assert [kind for kind in _own_tool_kinds() if kind.replace("/", ".") not in SHIPPED | INTERNAL] == []


def test_the_guard_sees_journal_entries_and_handles() -> None:
    assert {entry["tool"] for _, entry in _journal_entries()} >= {BUILD_TOOL}
    assert {handle["status"] for _, handle in _handles()} >= {"running", "succeeded", "failed", "interrupted"}


@pytest.mark.parametrize(
    ("block", "entry"), _journal_entries(), ids=lambda value: value if isinstance(value, str) else ""
)
def test_a_journal_example_is_a_job_the_shipped_server_starts(block: str, entry: dict[str, Any]) -> None:
    tool, kind = entry["tool"], entry["kind"]
    assert tool in RUNNABLE, (
        f"{block}: {tool} is no public tool the shipped flags turn on and the wiring binds"
    )
    assert kind in STARTS.get(tool, set()) or (tool == "jobs.start" and JOB_KINDS.get(kind) is not None), (
        f"{block}: {tool} starts no job of the kind {kind} in this release"
    )
    assert violations(RUNNABLE[tool]["id"], entry["arguments"]) == [], f"{block}: arguments of {tool}"


@pytest.mark.parametrize(
    ("block", "handle"), _handles(), ids=lambda value: value if isinstance(value, str) else ""
)
def test_a_handle_example_is_a_job_of_a_kind_the_shipped_server_runs(
    block: str, handle: dict[str, Any]
) -> None:
    assert _runs(handle["kind"]), f"{block}: the shipped server runs no job of the kind {handle['kind']}"


def test_the_wiring_registers_no_kind_for_jobs_start() -> None:
    """The reason no example starts a job through ``jobs.start``: it ships off and, with its flag on, runs no kind."""
    assert "jobs.start" not in _flags_on()
    assert [kind for kind in ("collision/sweep", "fem/solve") if JOB_KINDS.get(kind) is not None] == []
