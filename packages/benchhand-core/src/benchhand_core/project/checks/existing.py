# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An existing part needs an interface, under the ``references`` save check (design-v8.7 §2, Sourcing and role,
INV-4)."""

from __future__ import annotations

from collections.abc import Mapping

from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectOccurrence1
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply

from benchhand_core.project.checks.status import FAIL, Issue, issue
from benchhand_core.project.load import part_file


def existing_issues(
    parts: Mapping[str, PartFile], interfaces: InterfacesFile, assembly: AssemblyFile
) -> list[Issue]:
    """Each existing part must be an end of an interface whose other end is a part that isn't existing. An end names
    a part by its PN or by one of its occurrences. An interface between two existing parts counts for neither, and
    an end that names no part counts for nothing."""
    placed = {
        name: each.pn
        for name, each in (assembly.occurrence or {}).items()
        if isinstance(each, ProjectOccurrence1)
    }
    joined: set[str] = set()
    for each in interfaces.root.values():
        ends = [_part_of(end.occ, parts, placed) for end in (each.a, each.b)]
        for here, there in (ends, ends[::-1]):
            if here is not None and there is not None and parts[there].supply is not PartSupply.existing:
                joined.add(here)
    return [
        issue(
            FAIL,
            "existing.interface_missing",
            part_file(pn),
            f"existing part {pn} has no interface to a part that isn't existing",
            subject=pn,
        )
        for pn, part in parts.items()
        if part.supply is PartSupply.existing and pn not in joined
    ]


def _part_of(end: str, parts: Mapping[str, PartFile], placed: Mapping[str, str]) -> str | None:
    """The PN an interface end names, or ``None`` when it names no part of the project."""
    pn = end if end in parts else placed.get(end)
    return pn if pn in parts else None
