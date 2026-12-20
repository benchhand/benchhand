# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each bundled tool schema is self-contained (spec 011, FR-070; research R19; CWE-345).

A bundle must hold no reference that leaves it, so validating against it never reaches past the installed
package. ``non_local_refs`` walks what a JSON Schema 2020-12 validator can evaluate as a schema: the root, every
subschema keyword below a schema it evaluates, and the target of every ``$ref``, ``$dynamicRef`` or
``$recursiveRef``, found with the ``referencing`` resolver the validator itself uses. A local pointer into an
annotation or a data keyword is followed too, because the validator evaluates whatever it points at. Data and
annotations that no reference reaches are never read as schemas.

The registry used to run this check each time it loaded. The bundles ship with the package and are generated, so
the check runs here, over every bundle."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import benchhand_contracts
import pytest
from referencing import Registry
from referencing._core import Resolver
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

PACKAGE = Path(benchhand_contracts.__file__).parent
BUNDLES = [
    *sorted((PACKAGE / "tools").glob("*.schema.json")),
    *sorted((PACKAGE / "internal_tools").glob("*.schema.json")),
]
"""The public registry's bundles and the internal registry's (spec 016, FR-060)."""
DIALECT = "https://json-schema.org/draft/2020-12/schema"
REF_KEYWORDS = ("$ref", "$dynamicRef", "$recursiveRef")
METADATA_KEYWORDS = ("$schema", "$id", "$anchor", "$dynamicAnchor")
ROOT = "/"
REMOTE = {"$ref": "https://example.com/other.schema.json"}


def declares_dialect(schema: dict[str, Any]) -> bool:
    dialect = schema.get("$schema", DIALECT)
    return isinstance(dialect, str) and dialect.rstrip("#") == DIALECT


def malformed_metadata(schema: dict[str, Any]) -> list[str]:
    """The pointer of each subschema the resolver crawls for anchors whose metadata isn't a string; the resolver
    raises on such a value, so this is checked before any reference is resolved."""
    return sorted({place for node, place in _crawled(schema) if _malformed(node, root=node is schema)})


def _malformed(node: dict[str, Any], *, root: bool) -> bool:
    keywords = METADATA_KEYWORDS[1:] if root else METADATA_KEYWORDS
    return any(not isinstance(node.get(key, ""), str) for key in keywords)


def _crawled(schema: dict[str, Any]) -> Iterable[tuple[dict[str, Any], str]]:
    """Each object subschema the resolver crawls from the root to find an anchor, with its pointer. A subschema
    in another dialect is yielded but not descended into."""
    places = _places(schema)
    pending: list[dict[str, Any]] = [schema]
    seen: set[int] = set()
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        yield node, places.get(id(node), ROOT)
        if node is not schema and not declares_dialect(node):
            continue
        try:
            children = list(DRAFT202012.subresources_of(node))
        except (AttributeError, TypeError):  # a subschema map or list that isn't one
            continue
        pending.extend(child for child in children if isinstance(child, dict))


def non_local_refs(schema: object) -> list[str]:
    """The pointer of each schema in ``schema`` that a validator can reach and that holds a reference leaving the
    document, a local reference to nothing or to no schema, a nested ``$id``, a nested ``$schema`` naming another
    dialect, or a subschema keyword whose value isn't a schema. ``ROOT`` names the root, and stands for the whole
    document when it isn't an object with a string ``$id`` or none."""
    if not isinstance(schema, dict) or not isinstance(schema.get("$id", ""), str):
        return [ROOT]
    unsafe = sorted(
        {
            place
            for node, place in _crawled(schema)
            if _malformed(node, root=node is schema) or (node is not schema and not declares_dialect(node))
        }
    )
    if unsafe:
        return unsafe
    resolver = Registry().resolver_with_root(DRAFT202012.create_resource(schema))
    places = _places(schema)
    found: set[str] = set()
    pending: list[Any] = [schema]
    seen: set[int] = set()
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        reached, sound = _reached(node, resolver, nested=node is not schema)
        if not sound:
            found.add(places.get(id(node), ROOT))
        pending.extend(reached)
    return sorted(found)


def _reached(node: dict[str, Any], resolver: Resolver[Any], *, nested: bool) -> tuple[list[Any], bool]:
    """The object schemas the validator can evaluate next from ``node``, and whether ``node`` is sound."""
    sound = not (nested and ("$id" in node or not declares_dialect(node)))
    try:
        children = list(DRAFT202012.subresources_of(node))
    except (AttributeError, TypeError):
        children, sound = [], False
    for key in REF_KEYWORDS:
        if key in node:
            target = _target(node[key], resolver)
            sound = sound and target is not None
            children.extend(target or ())
    sound = sound and all(isinstance(child, dict | bool) for child in children)
    return [child for child in children if isinstance(child, dict)], sound


def _target(ref: object, resolver: Resolver[Any]) -> tuple[Any] | None:
    """What the local reference ``ref`` resolves to, or None when it leaves the document or reaches nothing."""
    if not isinstance(ref, str) or not ref.startswith("#"):
        return None
    try:
        return (resolver.lookup(ref).contents,)
    except (Unresolvable, LookupError, TypeError, ValueError):  # a non-numeric array index is a ValueError
        return None


def _places(schema: dict[str, Any]) -> dict[int, str]:
    """The JSON Pointer of every object in ``schema``, by its identity."""
    places: dict[int, str] = {}
    pending: list[tuple[Any, tuple[str | int, ...]]] = [(schema, ())]
    while pending:
        node, parts = pending.pop()
        if isinstance(node, dict):
            places.setdefault(id(node), _pointer(parts))
        pending.extend((child, (*parts, key)) for key, child in _items(node))
    return places


def _pointer(parts: tuple[str | int, ...]) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts) or ROOT


def _items(node: object) -> Iterable[tuple[str | int, object]]:
    if isinstance(node, dict):
        return node.items()
    if isinstance(node, list):
        return enumerate(node)
    return ()


@pytest.mark.parametrize("bundle", BUNDLES, ids=lambda path: f"{path.parent.name}/{path.name}")
def test_a_bundled_tool_schema_reaches_no_reference_outside_itself(bundle: Path) -> None:
    schema = json.loads(bundle.read_text())

    assert declares_dialect(schema)
    assert malformed_metadata(schema) == []
    assert non_local_refs(schema) == []


def test_each_offending_schema_is_named_by_its_pointer() -> None:
    schema = {
        "$id": "https://example.com/bundle.schema.json",
        "properties": {"a/b": {"$ref": "#/x-hidden"}, "fine": {"$ref": "#/$defs/Fine"}},
        "x-hidden": dict(REMOTE),
        "$defs": {"Fine": {"type": "string"}, "Bad": {"items": dict(REMOTE)}},
    }

    assert non_local_refs(schema) == ["/$defs/Bad/items", "/x-hidden"]


def test_a_document_that_is_no_schema_object_is_named_at_its_root() -> None:
    assert non_local_refs([]) == [ROOT]
    assert non_local_refs({"$id": 5}) == [ROOT]
    assert non_local_refs({"$ref": "https://example.com/x"}) == [ROOT]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"properties": {"value": {"$ref": "other.schema.json#/$defs/X"}}}, id="relative-ref"),
        pytest.param(
            {"properties": {"value": {"allOf": [{"$dynamicRef": "https://example.com/x"}]}}},
            id="dynamic-ref-in-a-list",
        ),
        pytest.param(
            {
                "properties": {"value": {"$id": "https://example.com/nested", "$ref": "#/$defs/X"}},
                "$defs": {"X": {}},
            },
            id="nested-id",
        ),
        pytest.param(
            {"properties": {"value": {"$ref": "#/x-a"}}, "x-a": {"$ref": "#/x-b"}, "x-b": REMOTE}, id="chain"
        ),
        pytest.param(
            {"properties": {"value": {"$ref": "#/properties/data/const"}, "data": {"const": REMOTE}}},
            id="via-data",
        ),
        pytest.param({"properties": {"value": {"$ref": "#/$defs/Missing"}}}, id="to-nothing"),
        pytest.param(
            {"properties": {"value": {"$ref": "#/x-list/name"}}, "x-list": []}, id="bad-array-index"
        ),
        pytest.param({"properties": {"value": {"allOf": 5}}}, id="subschema-list-that-is-not-one"),
        pytest.param(
            {
                "properties": {
                    "value": {"$schema": "http://json-schema.org/draft-07/schema#", "$ref": "#/$defs/X"}
                },
                "$defs": {"X": {}},
            },
            id="nested-other-dialect",
        ),
        pytest.param(
            {
                "properties": {"value": {"$ref": "#a"}, "other": {"$anchor": 5}},
                "$defs": {"A": {"$anchor": "a"}},
            },
            id="anchor-that-is-not-a-string",
        ),
    ],
)
def test_a_schema_that_can_reach_a_non_local_reference_is_named(change: dict[str, Any]) -> None:
    schema = {"$id": "https://example.com/bundle.schema.json"} | change

    assert non_local_refs(schema) != []


def test_a_ref_key_inside_data_or_an_annotation_no_reference_reaches_is_not_a_reference() -> None:
    value = {
        "const": REMOTE,
        "examples": [REMOTE],
        "default": REMOTE,
        "x-note": REMOTE,
        "$ref": "#/$defs/Local",
    }
    schema = {"properties": {"value": value}, "$defs": {"Local": {"$ref": "#"}}}

    assert non_local_refs(schema) == []
