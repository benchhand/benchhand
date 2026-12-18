# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The print-setting rules of a part that the record/part schema can't state (spec 005, FR-071 and FR-075).

JSON Schema compares whole list items only, so two items that share a key and differ elsewhere pass it. This rule
refuses them, each as an error at the repeated item:

- `part.print_modifier_duplicate`: two modifier regions of an operation's `print_settings` share an `id`;
- `part.tradeoff_duplicate`: two `supports.tradeoffs` entries of an operation name one `surface` and one `region`.
  A trade-off clears only the contact region it names, so the key is the pair (FR-075).

A finding names the part by its part number and the item by its JSON Pointer; it never quotes record text. The
infill range and the cosmetic-face trade-off checks of FR-073 and FR-075 join this module with their own task.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Part, as_json

MODIFIER_DUPLICATE = "part.print_modifier_duplicate"
TRADEOFF_DUPLICATE = "part.tradeoff_duplicate"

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
    return [
        finding
        for pn, part in sorted(parts.items())
        for where, operation in _operations(as_json(part))
        for unique in UNIQUE
        for finding in _repeats(pn, where, operation, unique)
    ]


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
