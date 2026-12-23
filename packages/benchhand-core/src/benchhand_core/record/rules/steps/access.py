# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the access plan and the summary (see `record.rules.assembly_steps`)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.record.rules.assembly import (
    Inventory,
)
from benchhand_core.record.rules.steps.model import (
    JOINING,
    AssemblyOperation,
    AssemblyState,
    JsonDict,
    Operations,
    Tool,
    Vec,
)
from benchhand_core.record.rules.steps.normalize import _inventory_within_budget
from benchhand_core.record.rules.steps.sequence import sequence

# --------------------------------------------------------------------------- access plan


@dataclass(frozen=True)
class AccessRequest:
    """What a geometric access check of one step needs (assembly_operations.py:575): the operated occurrence
    (`part`), the one that travels (`moving`, None when the step moves no part) and its direction in the
    `frame` occurrence's model frame, the tools, and the occurrences present at that state as obstacles (the
    moving part and its receiver excluded for the part path; the operated part excluded for the tools).
    `path` is the declared insertion path (receiver frame), None for the default straight line along
    `direction`. `unknown` lists what keeps reach unknown."""

    operation: AssemblyOperation
    part: str
    frame: str
    direction: Vec | None
    path_obstacles: frozenset[str]
    tool_obstacles: frozenset[str]
    tools: tuple[Tool, ...]
    unknown: tuple[str, ...]
    path: tuple[Vec, ...] | None = None

    @property
    def moving(self) -> str | None:
        """The occurrence that travels: the part of a joining, close or disassemble step, else None."""
        return self.part if travels(self.operation) else None

    @property
    def removal(self) -> bool:
        """Whether the part path runs away from the receiver (along direction): a disassemble."""
        return self.operation.removes


def travels(op: AssemblyOperation) -> bool:
    """Whether the step moves its part along a path: a joining step, a place, a close or a disassemble."""
    return op.kind in JOINING or op.kind in ("place", "close", "disassemble")


def _tool_unknowns(tool: Tool) -> list[str]:
    if not tool.declared:
        return [f"tool {tool.name!r} is a name only: its reach and envelope are unknown"]
    unknown = []
    if tool.envelope_artifact is None:
        unknown.append(f"tool {tool.name!r} has no sourced envelope solid: its reach is unknown")
    if tool.approach is None:
        unknown.append(f"tool {tool.name!r} has no approach direction")
    return unknown


def _access_unknowns(op: AssemblyOperation, state: AssemblyState) -> tuple[str, ...]:
    unknown: list[str] = []
    if travels(op) and op.direction is None:
        unknown.append(f"{op.id} has no direction: its part path is unknown")
    if op.id in state.unresolved:
        unknown.append(state.unresolved[op.id])
    for tool in op.tools:
        unknown.extend(_tool_unknowns(tool))
    return tuple(unknown)


def access_plan(
    operations: Operations, inventory: Inventory | None = None, existing: frozenset[str] = frozenset()
) -> tuple[AccessRequest, ...]:
    """One AccessRequest per step, from the declared sequence (assembly_operations.py:589). `existing` names the
    existing occurrences, as validate gives them to `sequence` (`BuildFacts.existing`): each is in place from the start
    of every build, a sub-build's included, so it is an obstacle of every step it isn't removed before (FR-007).
    OperationsError `assembly.too_large` for an inventory past the size budget (FR-055)."""
    _inventory_within_budget(inventory)
    state = sequence(operations, inventory, existing)
    requests = []
    for step in state.steps:
        op = step.operation
        after = set(step.present) | ({step.part} if op.installs else set())
        path_obstacles = frozenset(after - {step.part} - ({step.into} if step.into else set()))
        request = AccessRequest(
            op,
            step.part,
            step.into or step.part,
            op.direction,
            path_obstacles,
            frozenset(after - {step.part}),
            op.tools,
            _access_unknowns(op, state),
            op.path,
        )
        requests.append(request)
    return tuple(requests)


# --------------------------------------------------------------------------- summary


def _tool_row(tool: Tool) -> JsonDict:
    artifact = tool.envelope_artifact
    row: JsonDict = {
        "name": tool.name,
        "declared": tool.declared,
        "reach_known": tool.reach_known,
        "envelope": None if artifact is None else artifact[0],
    }
    if tool.envelope_part is not None:
        # A project part's built geometry (FR-053): `envelope` is null for it.
        row["envelope_part"] = tool.envelope_part
    return row


def _plain(value: Any) -> Any:
    """A record fact as plain JSON values: its read-only mappings and tuples as dicts and lists."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _hold_row(op: AssemblyOperation) -> JsonDict:
    """A hold's orientation, duration and cure as the record states them, each only when present; empty for any
    other kind (assembly_operations.py `_hold_summary`)."""
    row: JsonDict = {}
    if op.orientation is not None:
        row["orientation"] = list(op.orientation)
    if op.duration is not None:
        row["duration"] = _plain(op.duration)
    if op.cure is not None:
        row["cure"] = _plain(op.cure)
    return row


def _membership_row(op: AssemblyOperation) -> JsonDict:
    """The step's sub-build, its retaining steps (their ids, or the record's open fact with its reason) and its written
    instructions, each only when the record states it (FR-017, FR-021, FR-024)."""
    row: JsonDict = {}
    if op.sub_build is not None:
        row["sub_build"] = op.sub_build
    if op.retained_by is not None:
        row["retained_by"] = _plain(op.retained_by)
    if "instructions" in op.raw:
        row["instructions"] = _plain(op.raw["instructions"])
    return row


def _summary_row(op: AssemblyOperation) -> JsonDict:
    """One step's row: its set text fields, then its direction and path, then a hold's orientation, duration and
    cure, then its non-empty lists, then its sub_build, retained_by and instructions, then its tools, in the pin's key order (assembly_operations.py:825)."""
    row: JsonDict = {"id": op.id, "kind": op.kind, "part": op.part}
    texts = {
        "into": op.into,
        "interface": op.interface,
        "acceptance": op.acceptance,
        "verify_joint": op.verify_joint,
        "inspection": op.inspection,
        "fixture": op.fixture,
    }
    row.update({key: value for key, value in texts.items() if value is not None})
    if op.direction is not None:
        row["direction"] = list(op.direction)
    if op.path is not None:
        row["path"] = [list(point) for point in op.path]
    row.update(_hold_row(op))
    lists = {
        "features": op.features,
        "predecessors": op.predecessors,
        "closes": op.closes,
        "consumables": op.consumables,
    }
    row.update({key: list(value) for key, value in lists.items() if value})
    row.update(_membership_row(op))
    if op.tools:
        row["tools"] = [_tool_row(tool) for tool in op.tools]
    return row


def summary(operations: Operations) -> list[JsonDict]:
    """The normalized semantics as JSON, for drawing recipes and guide provenance (assembly_operations.py:825)."""
    return [_summary_row(op) for op in operations.items]
