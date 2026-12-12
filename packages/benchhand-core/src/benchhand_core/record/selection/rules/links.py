# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The requirement ids that a part's intent, the declared functions of a proposed part, or an interface's functional
contract name (spec 013 FR-007, FR-011). A requirement named there is on that part, whatever its subjects say. The
paths are the prototype's `_requirement_links`: functions, component functions, critical surfaces, route
operations, the service's requirements and the requirements of the loads it names, and an interface's functional
requirements, which are on its two ends."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from benchhand_contracts.models.record import common_schema, interfaces_schema, part_schema, product_schema


def _ids(items: Iterable[str | common_schema.RequirementId | common_schema.SemanticId] | None) -> set[str]:
    return {item if isinstance(item, str) else item.root for item in items or []}


def function_links(
    functions: part_schema.Functions | list[common_schema.FunctionEntry] | common_schema.FactUnknown | None,
) -> set[str]:
    """The requirement ids that a list of declared functions names."""
    entries = functions.root if isinstance(functions, part_schema.Functions) else functions
    if not isinstance(entries, list):
        return set()
    return {ident for entry in entries for ident in _ids(entry.requirements)}


def load_links(
    loads: product_schema.Loads | common_schema.FactUnknown | common_schema.FactNotApplicable,
) -> dict[str, set[str]]:
    """Each use-case load id with the requirement ids that the load names."""
    if not isinstance(loads, product_schema.Loads):
        return {}
    return {load.id: _ids(load.requirements) for load in loads.root}


def interface_ends(interface: interfaces_schema.Interface) -> list[str]:
    """What an interface joins, as the record writes it: its two ends and, for a clearance pair, each entry. An
    entry is a part number or an `@occurrence` reference, which the caller resolves to a part."""
    return [interface.from_, interface.to, *(ref.root for ref in interface.pair or [])]


def interface_links(interface: interfaces_schema.Interface) -> set[str]:
    """The requirement ids an interface's functional contract names."""
    return _ids(interface.functional.requirements) if interface.functional is not None else set()


def _service_links(service: part_schema.Service, loads: Mapping[str, set[str]]) -> set[str]:
    found = _ids(service.requirements)
    for load in _ids(service.loads):
        found |= loads.get(load, set())
    return found


def part_links(
    part: part_schema.BenchhandPartRecordDesignPartsPnPartYaml, loads: Mapping[str, set[str]]
) -> set[str]:
    """The requirement ids a part's intent names: its functions, component functions, critical surfaces, route
    operations and service, with the requirements of the use-case `loads` the service names."""
    intent = part.intent
    if intent is None:
        return set()
    found = function_links(intent.functions)
    for component in intent.components or []:
        found |= function_links(component.functions)
    if isinstance(intent.critical_surfaces, part_schema.CriticalSurfaces):
        found |= {ident for surface in intent.critical_surfaces.root for ident in _ids(surface.requirements)}
    if isinstance(intent.route, part_schema.Route):
        found |= {ident for op in intent.route.root for ident in _ids(op.requirements)}
    if isinstance(intent.service, part_schema.Service):
        found |= _service_links(intent.service, loads)
    return found
