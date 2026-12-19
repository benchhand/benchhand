# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The print-setting rules of a part that the record/part schema can't state (spec 005, FR-071, FR-073 and FR-075).

JSON Schema compares whole list items only, so two items that share a key and differ elsewhere pass it. This rule
refuses them, each as an error at the repeated item:

- `part.print_modifier_duplicate`: two modifier regions of an operation's `print_settings` share an `id`;
- `part.tradeoff_duplicate`: two `supports.tradeoffs` entries of an operation name one `surface` and one `region`.
  A trade-off clears only the contact region it names, so the key is the pair (FR-075).

It also gives, each as an error:

- `part.print_setting_out_of_range`: an infill percentage, the operation's or a modifier's, outside 0 to 100
  percent, compared in the canonical unit through `units.compare` (FR-073). A unit of another dimension than ratio
  gives `record.unit_dimension_mismatch` (FR-053) and no range finding. A comparison that is UNKNOWN gives its own
  code, never a pass;
- for an `fdm` operation whose `orientation.status` is `approved` (a `proposed` one gets neither finding, FR-075):
  `part.support_on_cosmetic_face`, a `supports.contact_regions` target on a `cosmetic` critical surface that no
  trade-off clears, and `part.tradeoff_dangling`, a trade-off whose `surface` is no cosmetic critical surface of the
  part, or whose `region` is no contact region of the operation on that surface. A target lies on a surface when
  both name the same `feature`, and the same `region` where both name one. A trade-off clears only the contact
  region it names, so two regions on one face need two trade-offs.

A finding names the part by its part number, the operation by its id and the item by its JSON Pointer; it quotes
numbers, units and semantic ids only, never free record text.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.common.quantity_schema import Quantity, Units

from benchhand_core.record import documents, units
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Part, as_json
from benchhand_core.record.units import Ordering, Unknown

MODIFIER_DUPLICATE = "part.print_modifier_duplicate"
TRADEOFF_DUPLICATE = "part.tradeoff_duplicate"
OUT_OF_RANGE = "part.print_setting_out_of_range"
SUPPORT_ON_COSMETIC_FACE = "part.support_on_cosmetic_face"
TRADEOFF_DANGLING = "part.tradeoff_dangling"

Trail = tuple[str | int, ...]


def _modifier_key(item: Mapping[str, Any]) -> str:
    return json.dumps(item.get("id"))


def _tradeoff_key(item: Mapping[str, Any]) -> str:
    return json.dumps([item.get("surface"), item.get("region")], sort_keys=True)


@dataclass(frozen=True)
class _Unique:
    """A list of an operation, `<holder>.<field>`, whose items are unique by `key`."""

    holder: str
    field: str
    key: Callable[[Mapping[str, Any]], str]
    code: str
    what: str


UNIQUE = (
    _Unique("print_settings", "modifiers", _modifier_key, MODIFIER_DUPLICATE, "a modifier region's id"),
    _Unique(
        "supports", "tradeoffs", _tradeoff_key, TRADEOFF_DUPLICATE, "a support trade-off's surface and region"
    ),
)


def check(parts: Mapping[str, Part]) -> list[Finding]:
    """The findings on the print settings and support trade-offs of every operation of `parts`."""
    findings: list[Finding] = []
    for pn, part in sorted(parts.items()):
        document = as_json(part)
        surfaces = _cosmetic_surfaces(document)
        for where, operation in _operations(document):
            findings.extend(
                finding for unique in UNIQUE for finding in _repeats(pn, where, operation, unique)
            )
            findings.extend(_infill_findings(pn, where, operation))
            findings.extend(_cosmetic_findings(pn, where, operation, surfaces))
    return findings


def _operations(document: Any) -> Iterator[tuple[Trail, Mapping[str, Any]]]:
    intent = document.get("intent") if isinstance(document, Mapping) else None
    route = intent.get("route") if isinstance(intent, Mapping) else None
    for index, operation in enumerate(route if isinstance(route, list) else []):
        if isinstance(operation, Mapping):
            yield ("intent", "route", index), operation


def _repeats(pn: str, where: Trail, operation: Mapping[str, Any], unique: _Unique) -> list[Finding]:
    """One finding at each item of the operation's list whose key an earlier item already has."""
    holder = operation.get(unique.holder)
    items = holder.get(unique.field) if isinstance(holder, Mapping) else None
    seen: set[str] = set()
    findings: list[Finding] = []
    for index, item in enumerate(items if isinstance(items, list) else []):
        if not isinstance(item, Mapping):
            continue
        found = unique.key(item)
        if found in seen:
            message = f"{pn}: {unique.what} repeats an earlier entry's"
            at = pointer(*where, unique.holder, unique.field, index)
            findings.append(error(unique.code, documents.part(pn).path, message, pointer=at, subject=pn))
        seen.add(found)
    return findings


# --- infill range (FR-073) ---------------------------------------------------------------------------------------

_ZERO = Quantity(value=0.0, units=Units("percent"))
_FULL = Quantity(value=100.0, units=Units("percent"))
RATIO = "ratio"


def _percentages(operation: Mapping[str, Any]) -> Iterator[tuple[Trail, Any]]:
    """Each infill percentage of the operation's print settings, the operation's and each modifier's, with the
    steps below the operation that reach it."""
    settings = operation.get("print_settings")
    if not isinstance(settings, Mapping):
        return
    infill = settings.get("infill")
    if isinstance(infill, Mapping):
        yield ("print_settings", "infill", "percentage"), infill.get("percentage")
    modifiers = settings.get("modifiers")
    for index, modifier in enumerate(modifiers if isinstance(modifiers, list) else []):
        infill = modifier.get("infill") if isinstance(modifier, Mapping) else None
        if isinstance(infill, Mapping):
            yield ("print_settings", "modifiers", index, "infill", "percentage"), infill.get("percentage")


def _quantity(raw: Any) -> Quantity | None:
    """`raw` as a single-value quantity, or None when it is no such quantity (the schema allows only one)."""
    try:
        return Quantity.model_validate(raw)
    except ValueError:
        return None


def _infill_findings(pn: str, where: Trail, operation: Mapping[str, Any]) -> list[Finding]:
    return [
        finding
        for steps, raw in _percentages(operation)
        if (quantity := _quantity(raw)) is not None
        for finding in _infill_range(pn, where, operation, steps, quantity)
    ]


def _infill_range(
    pn: str, where: Trail, operation: Mapping[str, Any], steps: Trail, quantity: Quantity
) -> list[Finding]:
    at = pointer(*where, *steps)
    path = documents.part(pn).path
    named = f"{pn}: operation {operation.get('id')}: the infill percentage at {at}"
    dimension = units.dimension_of(quantity)
    if dimension != RATIO:
        message = f"{named} has the unit {quantity.units.value}, a {dimension}, where a {RATIO} is expected"
        return [error(units.UNIT_DIMENSION_MISMATCH, path, message, pointer=at, subject=pn)]
    below, above = units.compare(quantity, _ZERO), units.compare(quantity, _FULL)
    for order in (below, above):
        if isinstance(order, Unknown):
            message = f"{named} can't be compared with 0 to 100 percent: {order.message}"
            return [error(order.code, path, message, pointer=at, subject=pn)]
    if below is Ordering.less or above is Ordering.greater:
        message = f"{named} is {quantity.value:.12g} {quantity.units.value}, outside 0 to 100 percent"
        return [error(OUT_OF_RANGE, path, message, pointer=at, subject=pn)]
    return []


# --- support contact on a cosmetic face (FR-075) -----------------------------------------------------------------


def _cosmetic_surfaces(document: Any) -> list[Mapping[str, Any]]:
    """The part's critical surfaces of role `cosmetic`; none while the surfaces are unknown or not applicable."""
    intent = document.get("intent") if isinstance(document, Mapping) else None
    surfaces = intent.get("critical_surfaces") if isinstance(intent, Mapping) else None
    return [
        surface
        for surface in (surfaces if isinstance(surfaces, list) else [])
        if isinstance(surface, Mapping) and surface.get("role") == "cosmetic"
    ]


def _list_of(holder: Any, name: str) -> list[Any]:
    found = holder.get(name) if isinstance(holder, Mapping) else None
    return found if isinstance(found, list) else []


def _target_key(target: Any) -> tuple[Any, Any, Any]:
    if not isinstance(target, Mapping):
        return (None, None, None)
    return (target.get("feature"), target.get("region"), target.get("component"))


def _lies_on(target: Any, surface: Mapping[str, Any]) -> bool:
    """Whether the contact region `target` lies on `surface`: the same feature, and the same region where both name
    one."""
    if not isinstance(target, Mapping) or target.get("feature") != surface.get("feature"):
        return False
    return not (target.get("region") and surface.get("region")) or target.get("region") == surface.get(
        "region"
    )


def _target_text(target: Any) -> str:
    feature, region, _ = _target_key(target)
    return f"feature {feature}" if region is None else f"feature {feature}, region {region}"


def _cosmetic_findings(
    pn: str, where: Trail, operation: Mapping[str, Any], surfaces: list[Mapping[str, Any]]
) -> list[Finding]:
    """The findings of an approved `fdm` operation's contact regions and trade-offs; none for any other."""
    orientation = operation.get("orientation")
    approved = isinstance(orientation, Mapping) and orientation.get("status") == "approved"
    if operation.get("kind") != "fdm" or not approved:
        return []
    supports = operation.get("supports")
    return [
        *_uncleared(pn, where, operation, surfaces, supports),
        *_dangling(pn, where, operation, surfaces, supports),
    ]


def _uncleared(
    pn: str, where: Trail, operation: Mapping[str, Any], surfaces: list[Mapping[str, Any]], supports: Any
) -> list[Finding]:
    cleared = {
        (item.get("surface"), _target_key(item.get("region")))
        for item in _list_of(supports, "tradeoffs")
        if isinstance(item, Mapping)
    }
    findings = []
    for index, target in enumerate(_list_of(supports, "contact_regions")):
        for surface in surfaces:
            if not _lies_on(target, surface) or (surface.get("id"), _target_key(target)) in cleared:
                continue
            at = pointer(*where, "supports", "contact_regions", index)
            message = (
                f"{pn}: operation {operation.get('id')}: the support contact on {_target_text(target)} lies on "
                f"the cosmetic surface {surface.get('id')}, and no trade-off names that surface and region"
            )
            findings.append(
                error(SUPPORT_ON_COSMETIC_FACE, documents.part(pn).path, message, pointer=at, subject=pn)
            )
    return findings


def _dangling(
    pn: str, where: Trail, operation: Mapping[str, Any], surfaces: list[Mapping[str, Any]], supports: Any
) -> list[Finding]:
    findings = []
    contacts = _list_of(supports, "contact_regions")
    for index, tradeoff in enumerate(_list_of(supports, "tradeoffs")):
        if not isinstance(tradeoff, Mapping):
            continue
        reason = _dangling_reason(tradeoff, surfaces, contacts)
        if reason is not None:
            at = pointer(*where, "supports", "tradeoffs", index)
            message = f"{pn}: operation {operation.get('id')}: the trade-off for surface {tradeoff.get('surface')} {reason}"
            findings.append(
                error(TRADEOFF_DANGLING, documents.part(pn).path, message, pointer=at, subject=pn)
            )
    return findings


def _dangling_reason(
    tradeoff: Mapping[str, Any], surfaces: list[Mapping[str, Any]], contacts: list[Any]
) -> str | None:
    """Why the trade-off names nothing: no cosmetic surface of that id, or no contact region of the operation on it
    that is its `region`; None when it names both."""
    named = [surface for surface in surfaces if surface.get("id") == tradeoff.get("surface")]
    if not named:
        return "names no cosmetic critical surface of the part"
    region = _target_key(tradeoff.get("region"))
    if any(
        _target_key(contact) == region and _lies_on(contact, surface)
        for contact in contacts
        for surface in named
    ):
        return None
    return f"names the region {_target_text(tradeoff.get('region'))}, which is no contact region of the operation on that surface"
