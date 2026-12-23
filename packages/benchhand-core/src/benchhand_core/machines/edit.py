# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The edits ``machine.new`` and ``machine.edit`` make to the library's bytes (design-v8.7 §7, Library writes;
bead bhn-gp6tx.6).

Each plan edits the text of ``machines.toml`` with ``tomlkit``, which keeps the user's comments, key order and
layout, and judges the whole result against the library contract and its byte cap before it gives the bytes. A plan
that can't give valid bytes gives findings and no bytes, so nothing invalid is ever written. A table such as
``calibrated`` or a press brake's ``rules`` is set field by field, and an edit of ``rules`` that gives another source
while keeping a figure the entry holds is ``machine.rules_relabel``
(:func:`~benchhand_core.machines.sheet_rules.relabel_findings`). An edit that gives a punch or a die another geometry
under the same name while it keeps a bend row that names the tool is ``machine.bend_stale``
(:func:`~benchhand_core.machines.sheet_rules.stale_bends`), and writes nothing until the edit restates or removes
``bends``. Writing the bytes is
:func:`~benchhand_core.machines.library.write_library`'s."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import tomlkit
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from tomlkit.items import InlineTable, Table

from benchhand_core.machines.library import Library, judge_library
from benchhand_core.machines.resolve import NOT_FOUND
from benchhand_core.machines.rules import rule_findings
from benchhand_core.machines.sheet_rules import relabel_findings, stale_bends, stale_findings

__all__ = ["EXISTS", "Planned", "plan_edit", "plan_new"]

EXISTS = "machine.exists"
TABLES = (Table, InlineTable)
"""The two ways TOML writes a table: ``[h2d.calibrated]`` and ``calibrated = { ... }``."""


@dataclass(frozen=True)
class Planned:
    """What an edit comes to: the library's new ``goal`` bytes and the machine's ``values`` in them, or the
    ``findings`` that stop it. ``changed`` names the fields
    the edit set, a field of a table as ``table.field``."""

    goal: bytes | None = None
    values: Mapping[str, Any] | None = None
    findings: tuple[Finding, ...] = ()
    changed: tuple[str, ...] = ()


def _stop(code: str, message: str, machine_id: str) -> Planned:
    finding = Finding(code=code, severity=Severity.error, subject=f"machine {machine_id}", message=message)
    return Planned(findings=(finding,))


def _document(library: Library) -> tomlkit.TOMLDocument:
    return tomlkit.parse(library.raw.decode()) if library.raw is not None else tomlkit.document()


def _judged(
    library: Library, document: tomlkit.TOMLDocument, machine_id: str, changed: tuple[str, ...]
) -> Planned:
    goal = document.as_string().encode()
    judged = judge_library(library.directory, goal)
    if not judged.usable:
        return Planned(findings=judged.findings)
    values = judged.entries[machine_id]
    if broken := rule_findings(machine_id, values, "the machine"):
        return Planned(findings=broken)
    return Planned(goal=goal, values=values, changed=changed)


def plan_new(library: Library, machine_id: str, process: str, fields: Mapping[str, Any]) -> Planned:
    """A new machine ``machine_id`` of ``process`` holding ``fields``, added to the library's text. Refused when the
    library holds the id. ``fields`` is complete: a call that leaves a required field out is answered before the
    library is read (:func:`~benchhand_core.machines.fields.missing_fields`)."""
    if machine_id in library.entries:
        return _stop(EXISTS, f"the machine library already holds a machine {machine_id}", machine_id)
    values = {"process": process, **fields}
    document = _document(library)
    if len(document):
        document.add(tomlkit.nl())
    document.add(machine_id, tomlkit.item(values))
    return _judged(library, document, machine_id, tuple(values))


def plan_edit(library: Library, machine_id: str, fields: Mapping[str, Any]) -> Planned:
    """The library's text with ``fields`` set on machine ``machine_id``: a field the edit names takes its value, and
    a table, such as ``calibrated``, is set field by field, whether the file writes it as a ``[h2d.calibrated]``
    table or an inline ``calibrated = { ... }``."""
    if machine_id not in library.entries:
        return _stop(NOT_FOUND, f"the machine library holds no machine {machine_id}", machine_id)
    held = library.entries[machine_id]
    stale = stale_findings(machine_id, stale_bends(held, fields), "the edit")
    if refused := (*relabel_findings(machine_id, held, fields, "the edit"), *stale):
        return Planned(findings=refused)
    document = _document(library)
    table = document[machine_id]
    assert isinstance(table, TABLES)  # the library contract makes each machine a table
    changed = _set(table, fields, "")
    return _judged(library, document, machine_id, tuple(changed))


def _set(table: Table | InlineTable, fields: Mapping[str, Any], prefix: str) -> list[str]:
    changed: list[str] = []
    for key, value in fields.items():
        held = table.get(key)
        if isinstance(value, dict) and isinstance(held, TABLES):
            changed.extend(_set(held, value, f"{prefix}{key}."))
        else:
            table[key] = value
            changed.append(f"{prefix}{key}")
    return changed
