# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The placements a ``unit@placement`` reference may name (project/assembly 0.3.0, ``ProjectUnitPlacementRef``;
bead bhn-la0f7), and the one rule that resolves one, which ``assembly_operations`` and ``assembly_order`` share.

A placement is an occurrence that places a subassembly and names no part. ``unit@placement`` names it when it places
``unit`` and sits in the build of the step that names it: the main build for a step with no ``sub_build``, else the
sub-build its ``sub_build`` names. Where a placement sits is read from its container up: a subassembly that no
occurrence places and no step builds adds no instance of its own, so the walk goes on to its ``parent``; the top is
the main build, a sub-build is itself, and a placed subassembly that no step builds is a build of its own, which no
step's ``sub_build`` names. A placement in another build is never resolved by falling back to the whole assembly,
so a top-level step can't install a unit inside a subassembly another occurrence places. A container that names no
subassembly, or a walk that meets a subassembly twice, can't be read.

The index is built once per check, from the assembly files as parsed (valid or not): each lookup is then a dict read,
and the walk up from a placement is bounded by the subassemblies."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.record.rules.steps.model import AssemblyOperation

UNREAD = "<unread>"
"""Where a placement sits when that can't be read. No build key has this form (``ProjectEntityId``)."""
_TOP = object()


def unit_reference(op: AssemblyOperation) -> tuple[str, str | None] | None:
    """The unit a step's ``part`` names and the placement that qualifies it: ``(unit, None)`` for a subassembly id,
    ``(unit, placement)`` for ``unit@placement``, else ``None``: a part number or an ``@`` and an occurrence id names
    a part."""
    if op.names_unit:
        return op.part, None
    unit, at, placement = op.part.partition("@")
    return (unit, placement) if unit and at and placement else None


@dataclass(frozen=True)
class Placements:
    """Each placement, by its id, with the unit it places and its container; the placements of each unit, in the
    order the assembly holds them; and what the walk up from a container reads."""

    placed: Mapping[str, tuple[str, Any]]
    by_unit: Mapping[str, tuple[str, ...]]
    parents: Mapping[str, Any]
    """Each subassembly that is a table -> its ``parent`` (``_TOP`` for none); another is absent."""
    stops: frozenset[str]
    """The subassemblies that hold an instance of their own: those an occurrence places and those a step builds."""

    @classmethod
    def index(cls, merged: Mapping[str, Any], builds: Iterable[str | None]) -> Placements:
        """The index of the merged assembly document ``merged``, whose steps build the sub-builds ``builds``."""
        occurrences = _mapping(merged.get("occurrence"))
        placed: dict[str, tuple[str, Any]] = {}
        units: set[str] = set()
        for key, entry in occurrences.items():
            sub = entry.get("sub") if isinstance(entry, Mapping) else None
            if not isinstance(sub, str):
                continue
            units.add(sub)
            if isinstance(key, str) and "pn" not in entry:
                placed[key] = (sub, entry.get("parent", _TOP))
        by_unit: dict[str, list[str]] = {}
        for key, (sub, _) in placed.items():
            by_unit.setdefault(sub, []).append(key)
        parents = {
            key: value.get("parent", _TOP)
            for key, value in _mapping(merged.get("subassembly")).items()
            if isinstance(key, str) and isinstance(value, Mapping)
        }
        stops = frozenset(units | {each for each in builds if each is not None})
        return cls(placed, {unit: tuple(keys) for unit, keys in by_unit.items()}, parents, stops)

    def build_of(self, placement: str) -> str | None:
        """The build ``placement`` sits in: ``None`` for the main build, a subassembly id, or ``UNREAD``."""
        container = self.placed[placement][1]
        seen: set[str] = set()
        while container is not _TOP:
            if not isinstance(container, str) or container not in self.parents or container in seen:
                return UNREAD
            if container in self.stops:
                return container
            seen.add(container)
            container = self.parents[container]
        return None

    def names(self, unit: str, placement: str, scope: str | None) -> bool:
        """Whether ``unit@placement`` names one instance of ``unit`` for a step of the build ``scope``."""
        found = self.placed.get(placement)
        return found is not None and found[0] == unit and self.build_of(placement) == scope

    def nameable(self, unit: str, scope: str | None) -> list[str]:
        """The placements of ``unit`` that a step of the build ``scope`` may name."""
        return [each for each in self.by_unit.get(unit, ()) if self.build_of(each) == scope]


def _mapping(value: Any) -> Mapping[Any, Any]:
    return value if isinstance(value, Mapping) else {}
