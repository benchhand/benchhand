# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The press brake's rules that span fields, which the machine contract can't state (design-v8.7 §§6, 7; bead
bhn-ni4ib.24).

The contract refuses a bend row without a ``source``, a row that states both ``k`` and ``k_by_r_over_t`` or neither,
a K over 1 under ``ansi`` or over 2 under ``din``, and any field it doesn't name. These rules judge what depends on
other fields, on values that already pass the contract:

- a tool name that two punches or two dies share is ``machine.tool_duplicate``;
- a gooseneck whose throat doesn't sit between its tip and its height, its bottom under its top, is
  ``machine.tool_geometry``;
- a row's ``punch`` or ``die`` that the entry lacks is ``machine.bend_tool_unknown``;
- a K table with two points at one r/t is ``machine.bend_k_form``;
- two rows with one material, thickness (to 0.01 mm), punch and die are ``bend.k_ambiguous``.

A finding names the field and the rule, never the value.

:func:`relabel_findings` judges an update of a table whose ``source`` labels all of its figures, a press brake's
``rules``: the update is laid over the table field by field, so one that gives another source and leaves a figure
of the table as it was would relabel that figure. It is ``machine.rules_relabel``, and nothing is resolved or
written.

:func:`stale_bends` judges an update of the tools: a punch or a die that it gives a new shape under the same name,
any field but ``name`` changed, while the update keeps the entry's bend rows that name the tool, leaves those rows
measured on another tool. Such a row is no evidence until the update restates or removes ``bends``. It is
``machine.bend_stale``: a ``machine.edit`` that would keep one writes nothing, and a project's override that keeps
one resolves without the row, so a coupon row of the old tool never makes the machine calibrated."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.process.sheet.bend_table import bend_key

__all__ = [
    "BEND_K_FORM",
    "BEND_STALE",
    "BEND_TOOL_UNKNOWN",
    "K_AMBIGUOUS",
    "RULES_RELABEL",
    "SOURCED",
    "TOOL_DUPLICATE",
    "TOOL_GEOMETRY",
    "relabel_findings",
    "sheet_rule_findings",
    "stale_bends",
    "stale_findings",
]

BEND_K_FORM = "machine.bend_k_form"
BEND_STALE = "machine.bend_stale"
BEND_TOOL_UNKNOWN = "machine.bend_tool_unknown"
K_AMBIGUOUS = "bend.k_ambiguous"
RULES_RELABEL = "machine.rules_relabel"
TOOL_DUPLICATE = "machine.tool_duplicate"
TOOL_GEOMETRY = "machine.tool_geometry"
SOURCED = ("rules",)
"""The tables whose one ``source`` states where all of their other fields came from."""
TOOLS = (("punches", "punch"), ("dies", "die"))
"""Each table of tools and the field of a bend row that names one of its tools."""


def _finding(code: str, machine_id: str, where: str, field: str, rule: str) -> Finding:
    return Finding(
        code=code,
        severity=Severity.error,
        subject=f"machine {machine_id}",
        message=f"{where}: {field}: {rule}",
    )


def _duplicate_tools(machine_id: str, values: Mapping[str, Any], where: str) -> Iterator[Finding]:
    for table in ("punches", "dies"):
        seen: set[str] = set()
        for index, tool in enumerate(values.get(table) or ()):
            if tool["name"] in seen:
                rule = f"another entry of {table} has this name"
                yield _finding(TOOL_DUPLICATE, machine_id, where, f"{table}.{index}.name", rule)
            seen.add(tool["name"])


def _row_tools(
    machine_id: str, where: str, index: int, row: Mapping[str, Any], names: Mapping[str, set[str]]
) -> Iterator[Finding]:
    for field, table in (("punch", "punches"), ("die", "dies")):
        if row[field] not in names[table]:
            rule = f"names a {field} that the entry's {table} don't hold"
            yield _finding(BEND_TOOL_UNKNOWN, machine_id, where, f"bends.{index}.{field}", rule)


def _throat(machine_id: str, where: str, index: int, punch: Mapping[str, Any]) -> Iterator[Finding]:
    bottom, top, height = punch.get("throat_bottom_mm"), punch.get("throat_top_mm"), punch["height_mm"]
    field = f"punches.{index}"
    if top is not None and top > height:
        yield _finding(
            TOOL_GEOMETRY, machine_id, where, f"{field}.throat_top_mm", "is over the punch's height_mm"
        )
    if bottom is not None and bottom >= (height if top is None else top):
        rule = "must be under throat_top_mm" if top is not None else "must be under the punch's height_mm"
        yield _finding(TOOL_GEOMETRY, machine_id, where, f"{field}.throat_bottom_mm", rule)


def _table_k(machine_id: str, where: str, index: int, row: Mapping[str, Any]) -> Iterator[Finding]:
    seen: set[float] = set()
    for point_index, point in enumerate(row.get("k_by_r_over_t") or ()):
        if point["r_over_t"] in seen:
            field = f"bends.{index}.k_by_r_over_t.{point_index}.r_over_t"
            yield _finding(BEND_K_FORM, machine_id, where, field, "repeats an r_over_t")
        seen.add(point["r_over_t"])


def _ambiguous(machine_id: str, where: str, bends: Sequence[Mapping[str, Any]]) -> Iterator[Finding]:
    first: dict[tuple[str, int, str, str], int] = {}
    for index, row in enumerate(bends):
        key = bend_key(row["material"], row["thickness_mm"], row["punch"], row["die"])
        if key in first:
            rule = f"same material, thickness, punch and die as bends.{first[key]}"
            yield _finding(K_AMBIGUOUS, machine_id, where, f"bends.{index}", rule)
        first.setdefault(key, index)


def sheet_rule_findings(machine_id: str, values: Mapping[str, Any], where: str) -> tuple[Finding, ...]:
    """Each rule that ``values``, press brake ``machine_id`` as the contract accepts it, breaks, as a finding whose
    message starts with ``where``, the file or the call."""
    names = {table: {tool["name"] for tool in values.get(table) or ()} for table in ("punches", "dies")}
    bends = values.get("bends") or ()
    found = list(_duplicate_tools(machine_id, values, where))
    for index, punch in enumerate(values.get("punches") or ()):
        found.extend(_throat(machine_id, where, index, punch))
    for index, row in enumerate(bends):
        found.extend(_row_tools(machine_id, where, index, row, names))
        found.extend(_table_k(machine_id, where, index, row))
    found.extend(_ambiguous(machine_id, where, bends))
    return tuple(found)


def relabel_findings(
    machine_id: str, base: Mapping[str, Any] | None, update: Mapping[str, Any], where: str
) -> tuple[Finding, ...]:
    """``machine.rules_relabel`` for each table of :data:`SOURCED` that ``update``, laid over ``base`` field by
    field, gives another ``source`` while keeping a figure of ``base``'s table that it doesn't restate: the kept
    figure would read as coming from the new source. An update that restates every figure, or keeps the source,
    relabels nothing."""
    found: list[Finding] = []
    for table in SOURCED:
        held = (base or {}).get(table)
        given = update.get(table)
        if not isinstance(held, Mapping) or not isinstance(given, Mapping) or "source" not in given:
            continue
        if dict(given["source"]) == dict(held.get("source") or {}):
            continue
        kept = [f"{table}.{name}" for name in held if name != "source" and name not in given]
        if kept:
            rule = (
                f"differs from the source of {', '.join(kept)}, which the update keeps; one source labels every "
                "figure of the table, so restate each kept figure under the new source"
            )
            found.append(_finding(RULES_RELABEL, machine_id, where, f"{table}.source", rule))
    return tuple(found)


def _shape(tool: Mapping[str, Any]) -> dict[str, Any]:
    """A tool's geometry: every field but its name."""
    return {key: value for key, value in tool.items() if key != "name"}


def _reshaped(held: Sequence[Mapping[str, Any]] | None, given: Sequence[Mapping[str, Any]]) -> set[str]:
    """The names of ``held``'s tools that ``given`` holds under the same name with another geometry."""
    before = {tool["name"]: _shape(tool) for tool in held or ()}
    return {tool["name"] for tool in given if tool["name"] in before and _shape(tool) != before[tool["name"]]}


def stale_bends(base: Mapping[str, Any] | None, update: Mapping[str, Any]) -> tuple[tuple[int, str], ...]:
    """Each bend row of ``base`` that ``update``, laid over it, keeps while it changes the geometry of a tool the row
    names, as the row's index and its field that names the tool, ``punch`` or ``die``. An update that states
    ``bends`` restates or removes every row, and keeps none."""
    if base is None or "bends" in update:
        return ()
    changed = {field: _reshaped(base.get(table), update[table]) for table, field in TOOLS if table in update}
    return tuple(
        (index, field)
        for index, row in enumerate(base.get("bends") or ())
        for field, names in changed.items()
        if row.get(field) in names
    )


def stale_findings(
    machine_id: str, stale: Sequence[tuple[int, str]], where: str, severity: Severity = Severity.error
) -> tuple[Finding, ...]:
    """``machine.bend_stale`` for each row of :func:`stale_bends`, at ``severity``: an error for a write that would
    keep the row, a warning for a resolution that leaves it out."""
    rule = (
        "names a {} whose geometry the update changes under the same name, so the row was measured on another tool "
        "and is no evidence; restate or remove the bend rows with the new tool"
    )
    return tuple(
        _finding(BEND_STALE, machine_id, where, f"bends.{index}.{field}", rule.format(field)).model_copy(
            update={"severity": severity}
        )
        for index, field in stale
    )
