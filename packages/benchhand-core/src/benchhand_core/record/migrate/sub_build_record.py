# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the row `assembly-bench-unit` reads from a prototype assembly before it moves a member: the occurrence
each step reference names, and what each subassembly gives its members.

The references resolve as `Inventory.resolve` reads them in the record (`rules/assembly.py`): `@id` names an
explicit occurrence a subassembly lists, and a bare PN names its one occurrence, an implicit one (the PN in a
subassembly's `parts`) or the one explicit occurrence of that PN. So `PN-0001` and `@body` that name one
occurrence are one member.

What a subassembly gives its members is its frame: the placements of it and its parents, outermost first, and the
nearest stated role and context group up its parent chain. A member moved into a new child keeps its composed
placement, role and context only when the subassembly it leaves and the child's parent have the same frame; a
frame that can't be worked out (a parent that no subassembly defines, a cycle of parent links) proves nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.record.rules.assembly import Inventory, Occurrence


@dataclass(frozen=True)
class Frame:
    """What a subassembly gives its members: its parent chain's placements, then the role and context group."""

    placements: tuple[Any, ...]
    role: Any
    context_group: Any


def _mappings(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _texts(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _explicit(data: Mapping[str, Any]) -> dict[str, Occurrence]:
    explicit: dict[str, Occurrence] = {}
    for raw in _mappings(data.get("occurrences")):
        ident, pn = raw.get("id"), raw.get("PN")
        if isinstance(ident, str) and isinstance(pn, str):
            explicit.setdefault(ident, Occurrence(ident, pn, explicit=True))
    return explicit


def _members(
    sub: Mapping[str, Any], explicit: Mapping[str, Occurrence], explicit_pns: set[str]
) -> list[Occurrence]:
    implicit = [
        Occurrence(pn, pn, explicit=False) for pn in _texts(sub.get("parts")) if pn not in explicit_pns
    ]
    listed = [explicit[ref[1:]] for ref in _texts(sub.get("occurrences")) if ref[1:] in explicit]
    return implicit + listed


@dataclass(frozen=True)
class UnitRecord:
    """The occurrences of a prototype assembly and its subassemblies' definitions, by id (the first of each)."""

    inventory: Inventory
    definitions: Mapping[str, Mapping[str, Any]]
    listings: tuple[
        Mapping[str, Any], ...
    ] = ()  # every subassembly, a repeated id and a repeated listing too

    @classmethod
    def read(cls, data: Any) -> UnitRecord:
        data = data if isinstance(data, Mapping) else {}
        explicit = _explicit(data)
        explicit_pns = {occurrence.pn for occurrence in explicit.values()}
        occurrences: dict[str, Occurrence] = {}
        group_of: dict[str, str] = {}
        definitions: dict[str, Mapping[str, Any]] = {}
        for sub in _mappings(data.get("subassemblies")):
            ident = sub.get("id")
            if not isinstance(ident, str):
                continue
            definitions.setdefault(ident, sub)
            for occurrence in _members(sub, explicit, explicit_pns):
                group_of.setdefault(occurrence.id, ident)
                occurrences.setdefault(occurrence.id, occurrence)
        listings = tuple(_mappings(data.get("subassemblies")))
        return cls(Inventory(occurrences, frozenset(), subassembly_of=group_of), definitions, listings)

    def final_owner(self, ref: str) -> str | None:
        """The id of a `final_assembly: true` subassembly that lists `ref` in `parts` or `occurrences`, whichever
        owner the record's first listing names: an edit that takes `ref` out of every list holding it takes it out
        of this one too."""
        for sub in self.listings:
            listed = (*_texts(sub.get("parts")), *_texts(sub.get("occurrences")))
            if sub.get("final_assembly") is True and ref in listed:
                return str(sub.get("id"))
        return None

    def resolve(self, ref: str) -> str | None:
        """The canonical reference (`@id`, or the PN of an implicit occurrence) of the occurrence `ref` names, or
        None when it names none or more than one."""
        found = self.inventory.resolve(ref)
        return found.ref if isinstance(found, Occurrence) else None

    def subassembly_of(self, ref: str) -> str | None:
        """The id of the subassembly that holds the occurrence of a canonical reference."""
        return self.inventory.subassembly_of.get(ref.removeprefix("@"))

    def frame(self, ident: str) -> Frame | None:
        """What subassembly `ident` gives its members, or None when its parent chain doesn't reach the top."""
        chain: list[Mapping[str, Any]] = []
        current: Any = ident
        seen: set[str] = set()
        while current is not None:
            if not isinstance(current, str) or current in seen or current not in self.definitions:
                return None
            seen.add(current)
            chain.append(self.definitions[current])
            current = chain[-1].get("parent")
        placements = tuple(sub["placement"] for sub in reversed(chain) if sub.get("placement") is not None)
        role = next((sub["role"] for sub in chain if sub.get("role") is not None), None)
        group = next((sub["context_group"] for sub in chain if sub.get("context_group") is not None), None)
        return Frame(placements, role, group)
