# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The keyword tables of the breaking-change check and the helpers that read a schema without a scope: JSON
equality, JSON pointers, ``$ref`` targets and annotation-free views."""

from __future__ import annotations

import json
import posixpath
from typing import Any
from urllib.parse import unquote

ANNOTATIONS = frozenset(
    ("title", "description", "$comment", "examples", "default", "deprecated", "readOnly", "writeOnly")
    + ("format",)  # an annotation in both validators (docs/contract/versioning.md)
)


"""Keywords that never reject an instance; ``x-*`` keywords are annotations too."""


DATA_KEYWORDS = ("const", "enum", "required", "dependentRequired")


"""Keywords whose values are instance data or property names, never schemas."""


SCHEMA_MAPS = ("properties", "patternProperties", "$defs", "dependentSchemas")


EQUIVALENT_SCHEMA_MAPS = (*SCHEMA_MAPS, "definitions")


"""The keywords whose values map names to schemas, which ``_equivalent`` walks whatever the names are."""


LOWER_BOUNDS = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties", "minContains")


UPPER_BOUNDS = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties", "maxContains")


BOUND_DEFAULTS = {"minContains": 1}


EXACT_KEYWORDS = ("$ref", "const", "pattern", "multipleOf", "contentMediaType", "contentEncoding")


RULE_KEYWORDS = frozenset(
    ("type", "enum", "required", "dependentRequired", "uniqueItems", *EXACT_KEYWORDS)
    + LOWER_BOUNDS
    + UPPER_BOUNDS
)


COVARIANT_SINGLES = (
    "items",
    "additionalProperties",
    "unevaluatedProperties",
    "unevaluatedItems",
    "propertyNames",
    "then",
    "else",
)


"""An absent subschema here means ``true``, and a wider subschema never makes the parent reject more."""


WALKED_KEYWORDS = frozenset(("properties", "$defs", "allOf", "anyOf", *COVARIANT_SINGLES))


STRICT_KEYWORDS = ("oneOf", "not", "if", "contains", "dependentSchemas")


"""Removing one of these drops a constraint, but any other change can make the parent reject more,
even when the subschema got wider: a wider ``oneOf`` branch can overlap another, ``not`` and ``if``
invert their subschema, and ``contains`` is bounded by ``maxContains``. A ``oneOf`` whose branches are
provably disjoint is the exception: it behaves like ``anyOf``. Removing one drops a constraint, which is a
widening unless an ``unevaluated*`` keyword can refuse what the subschema evaluated (``EVALUATING_KEYWORDS``).
``dependentSchemas`` is compared entry by entry (``_dependent_schemas``)."""


ITEM_EVALUATORS = ("items", "prefixItems", "contains")


PROPERTY_EVALUATORS = ("properties", "patternProperties", "additionalProperties", "dependentSchemas")


APPLICATOR_EVALUATORS = (
    "$ref",
    "allOf",
    "anyOf",
    "oneOf",
    "if",
    "then",
    "else",
    "unevaluatedProperties",
    "unevaluatedItems",
)


"""The keywords whose subschema marks instance members as evaluated. Items and properties each feed only
their own ``unevaluated*`` keyword. An applicator, or a nested ``unevaluated*``, can pass on either kind."""


EVALUATING_KEYWORDS = tuple(
    keyword
    for keyword in (*ITEM_EVALUATORS, *PROPERTY_EVALUATORS, *APPLICATOR_EVALUATORS)
    if keyword not in ("properties", "patternProperties", "prefixItems", "allOf")
)


"""The evaluators whose removal ``_evaluation_dropped`` checks. ``not`` isn't here: a ``not`` subschema must
fail, so it never evaluates anything. ``properties``, ``patternProperties`` and ``prefixItems`` have their
own rules, which report a removal, and ``allOf`` is checked by its branch count."""


BRANCH_EVALUATORS = frozenset((*ITEM_EVALUATORS, *PROPERTY_EVALUATORS, *APPLICATOR_EVALUATORS))


UNEVALUATED = ("unevaluatedProperties", "unevaluatedItems")


ROOT = ""


"""The name under which a whole contract, rather than one ``$defs`` entry, is a strict target."""


MAX_REF_DEPTH = 16


# How many schemas an alias's equivalence check follows before it stops treating the change as proved.
MAX_ALIAS_REACH = 256


def _semantic(node: Any) -> Any:
    """``node`` without annotations, so that a documentation change compares equal."""
    if isinstance(node, list):
        return [_semantic(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        if key in ANNOTATIONS or key.startswith("x-"):
            continue
        if key in DATA_KEYWORDS:
            result[key] = value
        elif key in SCHEMA_MAPS and isinstance(value, dict):
            result[key] = {name: _semantic(schema) for name, schema in value.items()}
        else:
            result[key] = _semantic(value)
    return result


def same_json(old: Any, new: Any) -> bool:
    """Whether two JSON values are equal as JSON texts: ``true`` is not ``1``, and ``1`` is not ``1.0``,
    where Python's ``==`` says both are. Object key order doesn't count."""
    return _json_text(old) == _json_text(new)


def _json_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=repr)


def _ref_target(rel_path: str, ref: str) -> tuple[str, str]:
    """``(contract path, JSON pointer)`` that ``ref`` in contract ``rel_path`` points at; the pointer is
    the whole fragment, percent-decoded, and ``ROOT`` for the contract itself."""
    target, _, fragment = ref.partition("#")
    target_path = rel_path
    if target:
        target_path = posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), target))
    return target_path, unquote(fragment)


def _pointer_tokens(pointer: str) -> list[str] | None:
    """The reference tokens of JSON pointer ``pointer``, with ``~1`` and ``~0`` unescaped (RFC 6901), or
    ``None`` when it isn't a pointer."""
    if not pointer.startswith("/"):
        return None
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]


def _pointer_target(schema: Any, pointer: str) -> Any:
    """The schema at ``pointer`` in contract ``schema`` (the root, without ``$defs``, for ``ROOT``), or
    ``None`` when the pointer names nothing."""
    if pointer == ROOT:
        return _definition(schema, ROOT)
    tokens = _pointer_tokens(pointer)
    if tokens is None:
        return None
    node = schema
    for token in tokens:
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and _is_array_index(token) and int(token) < len(node):
            node = node[int(token)]
        else:
            return None
    return node


def _is_array_index(token: str) -> bool:
    """Whether ``token`` is an RFC 6901 array index: ``0``, or digits without a leading zero."""
    return token == "0" or (token.isascii() and token.isdigit() and not token.startswith("0"))


def _definition_name(pointer: str) -> str:
    """The ``$defs`` entry that JSON pointer ``pointer`` points into, or ``ROOT`` for any other place."""
    tokens = _pointer_tokens(pointer)
    if tokens is not None and len(tokens) > 1 and tokens[0] == "$defs":
        return tokens[1]
    return ROOT


def _definition(schema: Any, name: str) -> Any:
    """The schema of ``$defs`` entry ``name`` (the root, without ``$defs``, for ``ROOT``)."""
    if not isinstance(schema, dict):
        return None
    if name == ROOT:
        return {key: value for key, value in schema.items() if key != "$defs"}
    return schema.get("$defs", {}).get(name)


def _without_definitions(schema: dict[str, Any], names: list[str]) -> dict[str, Any]:
    if not names:
        return schema
    definitions = {name: value for name, value in schema.get("$defs", {}).items() if name not in names}
    return {**schema, "$defs": definitions}


def _types(value: Any) -> set[str]:
    if value is None:
        return {"null", "boolean", "object", "array", "number", "integer", "string"}
    return set(value) if isinstance(value, list) else {value}


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _nested_refs(schema: Any) -> list[str]:
    """Every ``$ref`` string inside ``schema``, at any depth."""
    found: list[str] = []
    stack = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("$ref"), str):
                found.append(node["$ref"])
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return found


def _without_version(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    return {key: value for key, value in schema.items() if key != "x-version"}
