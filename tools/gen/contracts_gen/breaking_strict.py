# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Strict definitions and ``oneOf`` disjointness: the ``$defs`` that must not change, and the proof that the
branches of a ``oneOf`` overlap nowhere."""

from __future__ import annotations

import json
from collections.abc import Iterator
from itertools import combinations
from typing import Any

from .breaking_model import _NO_SCOPE, Scope
from .breaking_schema import (
    ANNOTATIONS,
    DATA_KEYWORDS,
    SCHEMA_MAPS,
    STRICT_KEYWORDS,
    _definition,
    _definition_name,
    _ref_target,
    _types,
)


def strict_definitions(contracts: dict[str, Any]) -> dict[str, set[str]]:
    """Per contract, the ``$defs`` names (``ROOT`` for the whole contract) that must not change.

    These are the targets of a ``$ref`` under a strict keyword such as ``oneOf``, and everything they
    reference in turn: the check can't tell whether a change to them makes the referrer reject more.
    """
    found: dict[str, set[str]] = {}
    pending = [
        (rel_path, ref)
        for rel_path, schema in contracts.items()
        for ref in _strict_refs(schema, Scope(contracts, rel_path))
    ]
    while pending:
        rel_path, ref = pending.pop()
        target_path, fragment = _ref_target(rel_path, ref)
        name = _definition_name(fragment)
        target = _definition(contracts.get(target_path), name)
        if target is None or name in found.setdefault(target_path, set()):
            continue
        found[target_path].add(name)
        pending += [(target_path, inner) for inner in _strict_refs(target, _NO_SCOPE, strict=True)]
    return found


def disjoint_branches(branches: list[Any], scope: Scope) -> bool:
    """Whether no instance can match two of ``branches``, so that a ``oneOf`` of them is an ``anyOf``.

    Two branches are disjoint when their types don't overlap, or when one is an object type and the
    other can't have a property that the first requires, with a value that the first allows.
    """
    resolved = [scope.resolve(branch) for branch in branches]
    return all(_disjoint(first, second) for first, second in combinations(resolved, 2))


def _disjoint(first: tuple[Any, Scope], second: tuple[Any, Scope]) -> bool:
    schema_a, schema_b = first[0], second[0]
    if not isinstance(schema_a, dict) or not isinstance(schema_b, dict):
        return False
    if not _overlapping_types(schema_a) & _overlapping_types(schema_b):
        return True
    if "object" not in (schema_a.get("type"), schema_b.get("type")):
        return False
    return _excludes(first, second) or _excludes(second, first)


def _overlapping_types(schema: dict[str, Any]) -> set[str]:
    types = _types(schema.get("type"))
    if types & {"number", "integer"}:
        types |= {"number", "integer"}
    return types


def _excludes(first: tuple[Any, Scope], second: tuple[Any, Scope]) -> bool:
    """Whether every object of ``first`` has a property that no object of ``second`` has with that value."""
    (schema_a, scope_a), (schema_b, scope_b) = first, second
    properties_a, properties_b = schema_a.get("properties", {}), schema_b.get("properties", {})
    for name in schema_a.get("required", []):
        if name not in properties_b:
            if schema_b.get("additionalProperties") is False and not schema_b.get("patternProperties"):
                return True
            continue
        values_a = _allowed_values(scope_a.resolve(properties_a.get(name, True))[0])
        values_b = _allowed_values(scope_b.resolve(properties_b[name])[0])
        if values_a is not None and values_b is not None and not values_a & values_b:
            return True
    return False


def _allowed_values(schema: Any) -> set[str] | None:
    """The JSON texts of the values a ``const`` or ``enum`` schema allows, or ``None`` for others."""
    if isinstance(schema, dict) and "const" in schema:
        return {json.dumps(schema["const"], sort_keys=True)}
    if isinstance(schema, dict) and isinstance(schema.get("enum"), list):
        return {json.dumps(value, sort_keys=True) for value in schema["enum"]}
    return None


def _strict_refs(node: Any, scope: Scope, strict: bool = False) -> Iterator[str]:
    """The ``$ref``s at or below a strict keyword in schema ``node``; with ``strict``, every ``$ref``."""
    if isinstance(node, list):
        for item in node:
            yield from _strict_refs(item, scope, strict)
    elif isinstance(node, dict):
        if strict and isinstance(node.get("$ref"), str):
            yield node["$ref"]
        yield from _keyword_strict_refs(node, scope, strict)


def _keyword_strict_refs(node: dict[str, Any], scope: Scope, strict: bool) -> Iterator[str]:
    """The strict ``$ref``s below each schema keyword of ``node``, which maps of schemas treat by their schemas."""
    for key, value in node.items():
        if key in DATA_KEYWORDS or key in ANNOTATIONS:
            continue
        if key in SCHEMA_MAPS and isinstance(value, dict):
            for schema in value.values():
                yield from _strict_refs(schema, scope, strict)
        else:
            yield from _strict_refs(value, scope, strict or _is_strict(key, value, scope))


def _is_strict(keyword: str, value: Any, scope: Scope) -> bool:
    if keyword == "oneOf":
        return not (isinstance(value, list) and disjoint_branches(value, scope))
    return keyword in STRICT_KEYWORDS
