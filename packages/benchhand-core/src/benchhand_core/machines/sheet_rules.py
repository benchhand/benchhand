# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The press brake's rules that span fields, which the machine contract can't state (design-v8.7 §§6, 7; bead
bhn-ni4ib.24).

The contract refuses a bend row without a ``source``, a K outside 0 to 2 and any field it doesn't name. These rules
judge what depends on other fields, on values that already pass the contract:

- a tool name that two punches or two dies share is ``machine.tool_duplicate``;
- a row's ``punch`` or ``die`` that the entry lacks is ``machine.bend_tool_unknown``;
- a row that states both ``k`` and ``k_by_r_over_t``, neither, or two points at one r/t is ``machine.bend_k_form``;
- a K outside its convention's range, 0 to 1 under ``ansi`` and 0 to 2 under ``din``, is ``machine.bend_k_range``;
- two rows with one material, thickness (to 0.01 mm), punch and die are ``bend.k_ambiguous``.

A finding names the field and the rule, never the value."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.process.sheet.bend_table import bend_key

__all__ = [
    "BEND_K_FORM",
    "BEND_K_RANGE",
    "BEND_TOOL_UNKNOWN",
    "K_AMBIGUOUS",
    "TOOL_DUPLICATE",
    "sheet_rule_findings",
]

BEND_K_FORM = "machine.bend_k_form"
BEND_K_RANGE = "machine.bend_k_range"
BEND_TOOL_UNKNOWN = "machine.bend_tool_unknown"
K_AMBIGUOUS = "bend.k_ambiguous"
TOOL_DUPLICATE = "machine.tool_duplicate"
K_LIMIT = {"ansi": 1.0, "din": 2.0}
"""The largest K a row may state, by convention: DIN 6935's k is 2K."""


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


def _row_k(machine_id: str, where: str, index: int, row: Mapping[str, Any]) -> Iterator[Finding]:
    scalar, table = row.get("k"), row.get("k_by_r_over_t")
    field = f"bends.{index}"
    if (scalar is None) == (table is None):
        yield _finding(BEND_K_FORM, machine_id, where, field, "give k or k_by_r_over_t, one of them")
        return
    limit = K_LIMIT[row["convention"]]
    if scalar is not None and scalar > limit:
        rule = f"k is over {limit:g}, the most the {row['convention']} convention allows"
        yield _finding(BEND_K_RANGE, machine_id, where, f"{field}.k", rule)
    yield from _table_k(machine_id, where, f"{field}.k_by_r_over_t", table or (), limit)


def _table_k(
    machine_id: str, where: str, field: str, points: Sequence[Mapping[str, Any]], limit: float
) -> Iterator[Finding]:
    seen: set[float] = set()
    for index, point in enumerate(points):
        if point["k"] > limit:
            rule = f"k is over {limit:g}, the most the row's convention allows"
            yield _finding(BEND_K_RANGE, machine_id, where, f"{field}.{index}.k", rule)
        if point["r_over_t"] in seen:
            yield _finding(BEND_K_FORM, machine_id, where, f"{field}.{index}.r_over_t", "repeats an r_over_t")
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
    for index, row in enumerate(bends):
        found.extend(_row_tools(machine_id, where, index, row, names))
        found.extend(_row_k(machine_id, where, index, row))
    found.extend(_ambiguous(machine_id, where, bends))
    return tuple(found)
