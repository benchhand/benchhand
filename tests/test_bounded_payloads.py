# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The x-bounded mark: a payload list that spec 008's cut may shorten (FR-037; data-model.md, "Payload marks for
the cut"; research R11; critique C2).

Every prefix of a marked list must validate against the resolved payload contract, so a cut payload validates, and
so does each part result.retrieve returns. After resolving every ``$ref``, a mark is refused on a schema that isn't
an array, on an array with ``minItems``, ``contains`` or ``minContains``, on an array reached through ``if``,
``then``, ``else``, ``dependentSchemas``, ``oneOf``, ``anyOf`` or ``not``, and on an array that a conditional of
its object names again. Each shipped marked list's fixture, the examples of the object that holds it, also
validates at every prefix.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.resources import files
from typing import Any
from urllib.parse import urldefrag, urljoin

import pytest
from benchhand_contracts import violations
from referencing import Registry, Resource

MARK = "x-bounded"
CONDITIONAL = frozenset({"if", "then", "else", "dependentSchemas", "oneOf", "anyOf", "not"})
"""The keywords under which a marked list's prefix may not validate: a branch or a condition can depend on it."""
LENGTH_RULES = ("minItems", "contains", "minContains")
"""The array keywords that a prefix of a valid list can fail."""
ONE_SCHEMA = (
    "items",
    "additionalProperties",
    "unevaluatedProperties",
    "unevaluatedItems",
    "contains",
    "propertyNames",
    "if",
    "then",
    "else",
    "not",
)
SCHEMA_LISTS = ("allOf", "anyOf", "oneOf", "prefixItems")
SCHEMA_MAPS = ("properties", "patternProperties", "dependentSchemas", "$defs")


@dataclass(frozen=True)
class Node:
    """A schema the walk reached: its document, its JSON Pointer there, and whether a conditional applies it."""

    schema: dict[str, Any]
    document: str
    pointer: str
    conditional: bool

    @property
    def where(self) -> str:
        return f"{self.document}#{self.pointer}"


def _escape(name: str) -> str:
    return name.replace("~", "~0").replace("/", "~1")


def _children(schema: dict[str, Any]) -> Iterator[tuple[str, str, Any]]:
    """Each subschema of ``schema`` as (keyword, pointer suffix, subschema)."""
    for keyword in ONE_SCHEMA:
        if isinstance(schema.get(keyword), dict):
            yield keyword, f"/{keyword}", schema[keyword]
    for keyword in SCHEMA_LISTS:
        for index, child in enumerate(schema.get(keyword, [])):
            yield keyword, f"/{keyword}/{index}", child
    for keyword in SCHEMA_MAPS:
        for name, child in schema.get(keyword, {}).items():
            yield keyword, f"/{keyword}/{_escape(name)}", child


def _resolve(registry: Registry, document: str, ref: str) -> tuple[dict[str, Any], str, str]:
    """The schema ``ref`` names from ``document``, with its own document and pointer."""
    target, fragment = urldefrag(urljoin(document, ref))
    return registry.resolver().lookup(f"{target}#{fragment}").contents, target, fragment


def walk(registry: Registry, root: str) -> Iterator[Node]:
    """Every schema reachable from ``root``, following each ``$ref``, once for each conditional context."""
    start = registry.resolver().lookup(root).contents
    stack = [Node(start, urldefrag(root).url, urldefrag(root).fragment, False)]
    seen: set[tuple[str, bool]] = set()
    while stack:
        node = stack.pop()
        if (node.where, node.conditional) in seen or not isinstance(node.schema, dict):
            continue
        seen.add((node.where, node.conditional))
        yield node
        if isinstance(node.schema.get("$ref"), str):
            schema, document, pointer = _resolve(registry, node.document, node.schema["$ref"])
            stack.append(Node(schema, document, pointer, node.conditional))
        for keyword, suffix, child in _children(node.schema):
            # A $defs entry applies only where a $ref names it, so it starts outside any conditional.
            conditional = keyword != "$defs" and (node.conditional or keyword in CONDITIONAL)
            stack.append(Node(child, node.document, node.pointer + suffix, conditional))


def _applied(registry: Registry, node: Node) -> list[dict[str, Any]]:
    """``node``'s schema and every schema it applies in place through ``$ref`` and ``allOf``, resolved."""
    pieces: list[dict[str, Any]] = []
    stack = [(node.schema, node.document)]
    while stack:
        schema, document = stack.pop()
        if not isinstance(schema, dict):
            continue
        pieces.append(schema)
        if isinstance(schema.get("$ref"), str):
            target, target_document, _pointer = _resolve(registry, document, schema["$ref"])
            stack.append((target, target_document))
        stack.extend((member, document) for member in schema.get("allOf", []))
    return pieces


def _mark_reasons(registry: Registry, node: Node) -> list[str]:
    pieces = _applied(registry, node)
    reasons = []
    if {piece["type"] for piece in pieces if "type" in piece} != {"array"}:
        reasons.append("not a list")
    if any(rule in piece for piece in pieces for rule in LENGTH_RULES):
        reasons.append("a length rule")
    if node.conditional or any(keyword in piece for piece in pieces for keyword in CONDITIONAL):
        reasons.append("under a conditional")
    return reasons


def _conditional_parts(schema: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Each subschema of an object's conditionals, its allOf members' included, down to the next property."""
    stack = [
        (child, keyword in CONDITIONAL) for keyword, _, child in _children(schema) if keyword in SCHEMA_LISTS
    ]
    stack += [(child, True) for keyword, _, child in _children(schema) if keyword in CONDITIONAL]
    while stack:
        part, conditional = stack.pop()
        if not isinstance(part, dict):
            continue
        if conditional:
            yield part
        for keyword, _, child in _children(part):
            if keyword in CONDITIONAL or keyword == "allOf":
                stack.append((child, conditional or keyword in CONDITIONAL))


def _renamed_by_a_conditional(node: Node) -> Iterator[str]:
    """The marked properties of ``node`` that one of its conditionals names again, so may narrow."""
    properties = node.schema.get("properties", {})
    marked = {
        name for name, child in properties.items() if isinstance(child, dict) and child.get(MARK) is True
    }
    for part in _conditional_parts(node.schema):
        yield from sorted(marked & part.get("properties", {}).keys())


def _add(refused: dict[str, list[str]], where: str, reasons: list[str]) -> None:
    for reason in reasons:
        if reason not in refused.setdefault(where, []):
            refused[where].append(reason)


def refused_marks(registry: Registry, roots: list[str]) -> dict[str, list[str]]:
    """Each refused mark's location, with why it is refused."""
    refused: dict[str, list[str]] = {}
    for root in roots:
        for node in walk(registry, root):
            if node.schema.get(MARK) is True and (reasons := _mark_reasons(registry, node)):
                _add(refused, node.where, reasons)
            for name in _renamed_by_a_conditional(node):
                _add(refused, f"{node.where}/properties/{_escape(name)}", ["named by a conditional"])
    return refused


# The shipped contracts.


def _shipped() -> tuple[Registry, list[str]]:
    resources = []

    def collect(folder: Any) -> None:
        for entry in folder.iterdir():
            if entry.is_dir():
                collect(entry)
            elif entry.name.endswith(".schema.json"):
                contents = json.loads(entry.read_text(encoding="utf-8"))
                resources.append((contents["$id"], Resource.from_contents(contents)))

    collect(files("benchhand_contracts") / "schemas")
    return Registry().with_resources(resources), sorted(uri for uri, _ in resources)


SHIPPED_REGISTRY, SHIPPED_ROOTS = _shipped()
FLOW = "https://benchhand.github.io/benchhand/contracts/flow/flow.schema.json"


def _shipped_marks() -> list[str]:
    found = {
        node.where
        for root in SHIPPED_ROOTS
        for node in walk(SHIPPED_REGISTRY, root)
        if node.schema.get(MARK) is True
    }
    return sorted(found)


SHIPPED_MARKS = _shipped_marks()


def test_the_walk_finds_the_shipped_marks() -> None:
    # The gate view's four sections (spec 012) are marked; the walk must see them, or the checks below prove nothing.
    assert {
        f"{FLOW}#/$defs/GateView/properties/items",
        f"{FLOW}#/$defs/GateView/properties/migrated_decisions",
        f"{FLOW}#/$defs/GateView/properties/evidence_blockers",
        f"{FLOW}#/$defs/GateView/properties/incomplete_scope",
    } <= set(SHIPPED_MARKS)


def test_every_shipped_mark_is_allowed() -> None:
    assert refused_marks(SHIPPED_REGISTRY, SHIPPED_ROOTS) == {}


def _holder(mark: str) -> tuple[str, str]:
    """The id of the object schema that holds the marked property, and the property's name."""
    holder, separator, name = mark.rpartition("/properties/")
    assert separator, f"{mark} is not an object property, so it has no fixture"
    return holder, name.replace("~1", "/").replace("~0", "~")


@pytest.mark.parametrize("mark", SHIPPED_MARKS)
def test_every_prefix_validates(mark: str) -> None:
    holder, name = _holder(mark)
    examples = SHIPPED_REGISTRY.resolver().lookup(holder).contents.get("examples", [])
    fixtures = [example for example in examples if isinstance(example.get(name), list)]
    assert fixtures, f"{holder} has no example that holds the marked list {name}"
    for fixture in fixtures:
        whole = fixture[name]
        for length in range(len(whole) + 1):
            assert violations(holder, {**fixture, name: whole[:length]}) == [], (name, length)


# Fixtures: each mark sits where it is only bad once a $ref is followed.

BASE = "https://example.test/"
DEFS = f"{BASE}defs.schema.json"
DIALECT = "https://json-schema.org/draft/2020-12/schema"
DEFS_SCHEMA = {
    "$schema": DIALECT,
    "$id": DEFS,
    "$defs": {
        "Name": {"type": "string"},
        "Names": {"type": "array", "items": {"$ref": "#/$defs/Name"}},
        "AtLeastOne": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/Name"}},
        "HoldsAdmin": {"type": "array", "contains": {"const": "admin"}},
        "Section": {
            "type": "object",
            "properties": {"entries": {"$ref": "#/$defs/Names", MARK: True}},
        },
    },
}


PAYLOAD = f"{BASE}payload.schema.json"
SECTION = f"{DEFS}#/$defs/Section/properties/entries"


def _refused(properties: dict[str, Any], **keywords: Any) -> dict[str, list[str]]:
    payload = {"$schema": DIALECT, "$id": PAYLOAD, "type": "object", "properties": properties, **keywords}
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in (DEFS_SCHEMA, payload)
    )
    return refused_marks(registry, [PAYLOAD])


def test_a_mark_on_a_plain_list_is_allowed() -> None:
    assert _refused({"items": {"$ref": "defs.schema.json#/$defs/Names", MARK: True}}) == {}


def test_mark_refused_on_non_list() -> None:
    refused = _refused({"title": {"$ref": "defs.schema.json#/$defs/Name", MARK: True}})
    assert refused == {f"{PAYLOAD}#/properties/title": ["not a list"]}


def test_mark_refused_with_min_items() -> None:
    refused = _refused({"items": {"$ref": "defs.schema.json#/$defs/AtLeastOne", MARK: True}})
    assert refused == {f"{PAYLOAD}#/properties/items": ["a length rule"]}


def test_mark_refused_with_contains() -> None:
    refused = _refused({"roles": {"$ref": "defs.schema.json#/$defs/HoldsAdmin", MARK: True}})
    assert refused == {f"{PAYLOAD}#/properties/roles": ["a length rule"]}


@pytest.mark.parametrize(
    ("keywords", "where", "reason"),
    [
        pytest.param(
            {
                "if": {"properties": {"status": {"const": "ok"}}},
                "then": {"properties": {"section": {"$ref": "defs.schema.json#/$defs/Section"}}},
                "else": {"properties": {"section": {"type": "null"}}},
            },
            SECTION,
            "under a conditional",
            id="if-then-else",
        ),
        pytest.param(
            {"oneOf": [{"$ref": "defs.schema.json#/$defs/Section"}, {"required": ["status"]}]},
            SECTION,
            "under a conditional",
            id="oneOf",
        ),
        pytest.param(
            {
                "properties": {"items": {"$ref": "defs.schema.json#/$defs/Names", MARK: True}},
                "allOf": [
                    {"if": {"required": ["status"]}, "then": {"properties": {"items": {"minItems": 1}}}},
                ],
            },
            f"{PAYLOAD}#/properties/items",
            "named by a conditional",
            id="narrowed-by-a-sibling-then",
        ),
    ],
)
def test_mark_refused_under_conditional(keywords: dict[str, Any], where: str, reason: str) -> None:
    keywords = dict(keywords)
    properties = keywords.pop("properties", {})
    assert _refused(properties, **keywords) == {where: [reason]}
