# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The names an assembly and its interfaces hold, under the ``references`` save check: each must resolve (design-v8.7
§2, typed cross-references, v4's; design-v4 §14, step 6: "an interface on an unknown PN is caught").

- An interface end names a part, by its PN or by one of its occurrences. An end that names neither, or names an
  occurrence that places a subassembly, is ``fail`` with ``interface.end_unknown``.
- An occurrence's or a kit line's ``pn`` names a part; an occurrence's ``sub`` and ``parent``, and a subassembly's
  ``parent``, name a subassembly. One that doesn't is ``fail`` with ``assembly.reference_unknown``. The loader
  refuses a cycle, but leaves a dangling name to this check (``project/assembly.py``)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.part_schema import PartFile

from benchhand_core.project.assembly import ASSEMBLY_FILE
from benchhand_core.project.checks.status import FAIL, Issue, issue
from benchhand_core.project.load import INTERFACES_FILE
from benchhand_core.record.finding import pointer


def placed_parts(assembly: AssemblyFile) -> dict[str, str]:
    """The PN each occurrence of a part places, by occurrence id."""
    return {name: each.pn for name, each in (assembly.occurrence or {}).items() if each.pn is not None}


def part_of(end: str, parts: Mapping[str, PartFile], placed: Mapping[str, str]) -> str | None:
    """The PN an interface end names, or ``None`` when it names no part of the project."""
    pn = end if end in parts else placed.get(end)
    return pn if pn in parts else None


def interface_end_issues(
    parts: Mapping[str, PartFile], interfaces: InterfacesFile, assembly: AssemblyFile
) -> list[Issue]:
    """An interface end that names no part of the project."""
    placed = placed_parts(assembly)
    found: list[Issue] = []
    for if_id, each in interfaces.root.items():
        for side, end in (("a", each.a), ("b", each.b)):
            if part_of(end.occ, parts, placed) is None:
                message = f"{if_id} end {side} names {end.occ!r}, which is no part and no occurrence of one"
                at = pointer(if_id, side, "occ")
                found.append(
                    issue(FAIL, "interface.end_unknown", INTERFACES_FILE, message, pointer=at, subject=if_id)
                )
    return found


def assembly_reference_issues(
    parts: Mapping[str, PartFile], assembly: AssemblyFile, documents: Mapping[str, Mapping[str, Any]]
) -> list[Issue]:
    """Each name of the assembly that resolves to nothing, at the file that holds it."""
    subs = assembly.subassembly or {}
    names: list[tuple[str, str, str, str | None, Mapping[str, Any]]] = []
    names.extend(("subassembly", key, "parent", each.parent, subs) for key, each in subs.items())
    for key, each in (assembly.occurrence or {}).items():
        names.append(("occurrence", key, "pn", each.pn, parts))
        names.append(("occurrence", key, "sub", each.sub, subs))
        names.append(("occurrence", key, "parent", each.parent, subs))
    names.extend(("kit", key, "pn", each.pn, parts) for key, each in (assembly.kit or {}).items())
    return list(_dangling(names, documents))


def _dangling(
    names: list[tuple[str, str, str, str | None, Mapping[str, Any]]],
    documents: Mapping[str, Mapping[str, Any]],
) -> Iterator[Issue]:
    for table, key, field, name, known in names:
        if name is not None and name not in known:
            kind = "part" if field == "pn" else "subassembly"
            message = f"{table} {key} names {field} {name!r}, which is no {kind} of the project"
            yield issue(
                FAIL,
                "assembly.reference_unknown",
                _holder(documents, table, key),
                message,
                pointer=pointer(table, key, field),
                subject=key,
            )


def _holder(documents: Mapping[str, Mapping[str, Any]], table: str, key: str) -> str:
    """The assembly file that defines ``key`` in ``table``."""
    for path, document in documents.items():
        entries = document.get(table)
        if isinstance(entries, Mapping) and key in entries:
            return path
    return ASSEMBLY_FILE
