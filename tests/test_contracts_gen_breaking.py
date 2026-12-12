# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The breaking-change check in contracts_gen.breaking, against the rules in docs/contract/versioning.md."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from contracts_gen.breaking import (
    BreakingChange,
    ContractReport,
    check_against,
    compare,
    compare_contracts,
    last_release_tag,
)
from contracts_gen.sources import SCHEMAS_OUT
from jsonschema import Draft202012Validator
from referencing import Registry
from referencing.jsonschema import DRAFT202012

WIDGET_ID = "https://example.invalid/widget.schema.json"
OBJECT: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "maxLength": 40},
        "kind": {"enum": ["kernel", "check"]},
        "count": {"type": "integer", "minimum": 0},
    },
    "required": ["name"],
    "$defs": {"Name": {"type": "string"}},
}


def _with(**changes: Any) -> dict[str, Any]:
    schema = json.loads(json.dumps(OBJECT))
    for pointer, value in changes.items():
        *parents, key = pointer.split("__")
        node = schema
        for part in parents:
            node = node[part]
        if value is None:
            del node[key]
        else:
            node[key] = value
    return schema


@pytest.mark.parametrize(
    ("new", "rule", "pointer"),
    [
        (_with(properties__count=None), "property-removed", "/properties/count"),
        (_with(**{"$defs": {}}), "definition-removed", "/$defs/Name"),
        (_with(required=["name", "kind"]), "required-added", "/required"),
        (_with(properties__kind={"enum": ["kernel"]}), "enum-value-removed", "/properties/kind/enum"),
        (_with(properties__count={"type": "string"}), "type-narrowed", "/properties/count/type"),
        (
            _with(properties__name={"type": "string", "maxLength": 20}),
            "bound-tightened",
            "/properties/name/maxLength",
        ),
        (_with(additionalProperties=False), "schema-closed", "/additionalProperties"),
        (_with(additionalProperties={"type": "string"}), "schema-constrained", "/additionalProperties"),
    ],
    ids=lambda value: value if isinstance(value, str) and not value.startswith("/") else None,
)
def test_compare_reports_a_breaking_change(new: dict[str, Any], rule: str, pointer: str) -> None:
    assert [(change.rule, change.pointer) for change in compare(OBJECT, new)] == [(rule, pointer)]


@pytest.mark.parametrize(
    "new",
    [
        _with(properties__extra={"type": "string"}),
        _with(properties__kind={"enum": ["kernel", "check", "render"]}),
        _with(properties__name={"type": "string", "maxLength": 80}),
        _with(properties__count={"type": "number", "minimum": 0}),
        _with(required=[]),
        _with(**{"$defs": {"Name": {"type": "string"}, "Other": {"type": "integer"}}}),
        _with(description="documentation only"),
    ],
    ids=[
        "optional-property",
        "enum-widened",
        "bound-loosened",
        "type-widened",
        "required-dropped",
        "definition-added",
        "description",
    ],
)
def test_compare_accepts_a_compatible_change(new: dict[str, Any]) -> None:
    assert list(compare(OBJECT, new)) == []


COVERAGE: dict[str, Any] = {
    "type": "object",
    "properties": {"status": {"enum": ["pass", "fail", "unknown"]}, "reason": {"type": "string"}},
    "required": ["status"],
    "additionalProperties": False,
    "allOf": [{"if": {"properties": {"status": {"const": "unknown"}}}, "then": {"required": ["reason"]}}],
}


def _kind(kind: str, **properties: Any) -> dict[str, Any]:
    """An object told apart from the other branches of a oneOf by its required ``kind``."""
    return {
        "type": "object",
        "properties": {"kind": {"const": kind}, "size": {"type": "integer"}, **properties},
        "required": ["kind"],
        "additionalProperties": False,
    }


def _changes(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, str]]:
    [report] = compare_contracts({"w.schema.json": old}, {"w.schema.json": new})
    return [(change.rule, change.pointer) for change in report.changes]


@pytest.mark.parametrize(
    ("old", "new", "instance", "rule", "pointer"),
    [
        (
            COVERAGE,
            {**COVERAGE, "allOf": [{**COVERAGE["allOf"][0], "else": {"required": ["reason"]}}]},
            {"status": "pass"},
            "schema-constrained",
            "/allOf/0/else",
        ),
        (
            {"oneOf": [{"type": "integer"}, {"type": "string"}]},
            {"oneOf": [{"type": "integer"}, {"type": "string"}, {"type": "number"}]},
            1,
            "unproven-change",
            "/oneOf",
        ),
        (
            {
                "oneOf": [{"$ref": "#/$defs/Count"}, {"type": "string"}],
                "$defs": {"Count": {"type": "integer"}},
            },
            {"oneOf": [{"$ref": "#/$defs/Count"}, {"type": "string"}], "$defs": {"Count": {}}},
            "text",
            "unproven-change",
            "/$defs/Count",
        ),
        (
            {"not": {"type": "string", "maxLength": 1}},
            {"not": {"type": "string"}},
            "ab",
            "unproven-change",
            "/not",
        ),
        (
            {"if": {"required": ["a"], "properties": {"a": {"const": 1}}}, "then": {"required": ["b"]}},
            {"if": {"required": ["a"]}, "then": {"required": ["b"]}},
            {"a": 2},
            "unproven-change",
            "/if",
        ),
        (
            {"type": "object", "additionalProperties": {"type": "string"}},
            {
                "type": "object",
                "properties": {"x": {"const": "y"}},
                "additionalProperties": {"type": "string"},
            },
            {"x": "z"},
            "const-changed",
            "/properties/x/const",
        ),
        (
            {"prefixItems": [{"type": "string"}]},
            {"prefixItems": [{"type": "string"}, {"type": "integer"}]},
            ["a", "b"],
            "unproven-change",
            "/prefixItems",
        ),
        (
            {"contains": {"type": "string"}, "minContains": 0},
            {"contains": {"type": "string"}},
            [1],
            "bound-tightened",
            "/minContains",
        ),
        (
            {"type": "object", "properties": {"a": {}, "b": {}}},
            {
                "type": "object",
                "properties": {"a": {}, "b": {}},
                "dependentSchemas": {"a": {"required": ["b"]}},
            },
            {"a": 1},
            "constraint-added",
            "/dependentSchemas/a",
        ),
        (
            {"type": "object", "dependentRequired": {"line": ["path"]}},
            {"type": "object", "dependentSchemas": {"line": {"anyOf": [{"required": ["host_path"]}]}}},
            {"line": 1, "path": "x"},
            "constraint-added",
            "/dependentSchemas/line",
        ),
        (
            {"type": "object", "dependentRequired": {"line": ["path"]}},
            {
                "type": "object",
                "dependentSchemas": {"line": {"anyOf": [{"required": ["path"], "maxProperties": 1}]}},
            },
            {"line": 1, "path": "x"},
            "constraint-added",
            "/dependentSchemas/line",
        ),
        (
            {"type": "object", "dependentSchemas": {"a": {"required": ["b"]}}},
            {"type": "object", "dependentSchemas": {"a": {"required": ["b", "c"]}}},
            {"a": 1, "b": 2},
            "unproven-change",
            "/dependentSchemas/a",
        ),
        (
            {
                "properties": {"a": {}},
                "unevaluatedProperties": False,
                "dependentSchemas": {"a": {"properties": {"b": {}}}, "z": {}},
            },
            {"properties": {"a": {}}, "unevaluatedProperties": False, "dependentSchemas": {"z": {}}},
            {"a": 1, "b": 2},
            "unproven-change",
            "/dependentSchemas/a",
        ),
    ],
    ids=[
        "else-added",
        "overlapping-oneOf-branch",
        "oneOf-target-widened",
        "not-widened",
        "if-widened",
        "property-under-additionalProperties",
        "prefixItems-extended",
        "minContains-default",
        "dependentSchemas-entry-added",
        "dependentSchemas-not-implied",
        "dependentSchemas-branch-asks-more",
        "dependentSchemas-entry-changed",
        "dependentSchemas-entry-removed-under-unevaluatedProperties",
    ],
)
def test_a_change_that_rejects_an_old_valid_instance_is_reported(
    old: dict[str, Any], new: dict[str, Any], instance: Any, rule: str, pointer: str
) -> None:
    assert Draft202012Validator(old).is_valid(instance)
    assert not Draft202012Validator(new).is_valid(instance)
    assert _changes(old, new) == [(rule, pointer)]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ({"type": "integer", "oneOf": [{"minimum": 0}, {"maximum": -10}]}, {"type": "integer"}),
        (COVERAGE, {**COVERAGE, "allOf": []}),
        (
            {"oneOf": [{"type": "integer", "description": "a count"}, {"type": "string"}]},
            {"oneOf": [{"type": "integer", "description": "how many"}, {"type": "string"}]},
        ),
        (
            {"properties": {"n": {"$ref": "#/$defs/Count"}}, "$defs": {"Count": {"type": "integer"}}},
            {"properties": {"n": {"$ref": "#/$defs/Count"}}, "$defs": {"Count": {"type": "number"}}},
        ),
        (
            {
                "oneOf": [{"$ref": "#/$defs/A"}, {"$ref": "#/$defs/B"}],
                "$defs": {"A": _kind("a"), "B": _kind("b")},
            },
            {
                "oneOf": [{"$ref": "#/$defs/A"}, {"$ref": "#/$defs/B"}, {"$ref": "#/$defs/C"}],
                "$defs": {"A": _kind("a", size={"type": "number"}), "B": _kind("b"), "C": _kind("c")},
            },
        ),
        (
            {"type": "object", "dependentRequired": {"line": ["path"], "column": ["line"]}},
            {
                "type": "object",
                "dependentRequired": {"column": ["line"]},
                "dependentSchemas": {
                    "line": {"anyOf": [{"required": ["path"]}, {"required": ["host_path"]}]},
                    "column": {"required": ["line"], "description": "needs line"},
                },
            },
        ),
    ],
    ids=[
        "oneOf-removed",
        "conditional-removed",
        "oneOf-description",
        "def-widened-outside-oneOf",
        "discriminated-oneOf-widened",
        "dependentRequired-moved-into-a-wider-dependentSchemas",
    ],
)
def test_a_widening_change_is_accepted(old: dict[str, Any], new: dict[str, Any]) -> None:
    assert _changes(old, new) == []


NO_UNEVALUATED = {"unevaluatedProperties": True, "unevaluatedItems": True}
CLOSED = {"unevaluatedProperties": False}
CLOSED_ITEMS = {"unevaluatedItems": False}
A_STRING = {"a": {"type": "string"}}
EVALUATING_REMOVALS = [
    (
        {
            **CLOSED,
            "oneOf": [
                {"properties": A_STRING, "required": ["a"]},
                {"properties": {"b": {"type": "integer"}}, "required": ["b"]},
            ],
        },
        {**CLOSED},
        {"a": "x"},
        [("evaluation-dropped", "/oneOf")],
    ),
    (
        {
            **CLOSED,
            "properties": {"kind": {"type": "string"}},
            "if": {"properties": {"kind": {"const": "a"}}, "required": ["kind"]},
            "then": {"properties": {"extra": {"type": "integer"}}},
        },
        {**CLOSED, "properties": {"kind": {"type": "string"}}},
        {"kind": "a", "extra": 1},
        [("evaluation-dropped", "/if"), ("evaluation-dropped", "/then")],
    ),
    (
        {
            **CLOSED,
            "properties": {"kind": {"type": "string"}},
            "if": {"properties": {"kind": {"const": "a"}}, "required": ["kind"]},
            "then": {"properties": {"extra": {"type": "integer"}}},
        },
        {**CLOSED, "properties": {"kind": {"type": "string"}}, "then": {"properties": {"extra": {}}}},
        {"kind": "a", "extra": 1},
        [("evaluation-dropped", "/if")],
    ),
    (
        {
            **CLOSED,
            "properties": {"kind": {"type": "string"}},
            "if": {"required": ["kind"]},
            "then": True,
            "else": {"properties": {"extra": {"type": "integer"}}},
        },
        {**CLOSED, "properties": {"kind": {"type": "string"}}, "if": {"required": ["kind"]}, "then": True},
        {"extra": 1},
        [("evaluation-dropped", "/else")],
    ),
    (
        {**CLOSED_ITEMS, "contains": {"type": "string"}},
        {**CLOSED_ITEMS},
        ["a"],
        [("evaluation-dropped", "/contains")],
    ),
    (
        {**CLOSED, "allOf": [{"properties": A_STRING}, {"properties": {"b": {"type": "integer"}}}]},
        {**CLOSED, "allOf": [{"properties": A_STRING}]},
        {"b": 1},
        [("evaluation-dropped", "/allOf")],
    ),
    (
        {**CLOSED, "anyOf": [{"properties": A_STRING}, {"properties": {"b": {}}}]},
        {**CLOSED},
        {"a": "x"},
        [("evaluation-dropped", "/anyOf")],
    ),
    (
        {**CLOSED, "additionalProperties": {"type": "string"}},
        {**CLOSED},
        {"a": "x"},
        [("evaluation-dropped", "/additionalProperties")],
    ),
    (
        {**CLOSED_ITEMS, "items": {"type": "string"}},
        {**CLOSED_ITEMS},
        ["a"],
        [("evaluation-dropped", "/items")],
    ),
    (
        {**CLOSED, "$ref": "#/$defs/A", "$defs": {"A": {"properties": A_STRING}}},
        {**CLOSED, "$defs": {"A": {"properties": A_STRING}}},
        {"a": "x"},
        [("evaluation-dropped", "/$ref")],
    ),
]
EVALUATING_IDS = [
    "oneOf",
    "if-and-then",
    "if-keeping-then",
    "else",
    "contains",
    "allOf-branch",
    "anyOf",
    "additionalProperties",
    "items",
    "ref",
]


@pytest.mark.parametrize(("old", "new", "instance", "expected"), EVALUATING_REMOVALS, ids=EVALUATING_IDS)
def test_removing_a_keyword_that_evaluates_under_an_unevaluated_keyword_is_reported(
    old: dict[str, Any], new: dict[str, Any], instance: Any, expected: list[tuple[str, str]]
) -> None:
    assert Draft202012Validator(old).is_valid(instance)
    assert not Draft202012Validator(new).is_valid(instance)
    assert _changes(old, new) == expected


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ({"oneOf": [{"properties": A_STRING}, {"required": ["b"]}]}, {}),
        ({"if": {"required": ["a"]}, "then": {"properties": A_STRING}}, {}),
        ({"if": {"required": ["a"]}, "then": {"properties": A_STRING}}, {"then": {"properties": A_STRING}}),
        ({"contains": {"type": "string"}}, {}),
        ({"allOf": [{"properties": A_STRING}, {"required": ["a"]}]}, {"allOf": [{"properties": A_STRING}]}),
        ({"anyOf": [{"properties": A_STRING}, {"required": ["a"]}]}, {}),
        ({"additionalProperties": {"type": "string"}}, {}),
        (
            {"$ref": "#/$defs/A", "$defs": {"A": {"properties": A_STRING}}},
            {"$defs": {"A": {"properties": A_STRING}}},
        ),
        ({"oneOf": [{"properties": A_STRING}], **NO_UNEVALUATED}, {**NO_UNEVALUATED}),
    ],
    ids=[
        "oneOf",
        "if-and-then",
        "if-keeping-then",
        "contains",
        "allOf-branch",
        "anyOf",
        "additionalProperties",
        "ref",
        "unevaluated-true",
    ],
)
def test_removing_a_keyword_that_evaluates_without_a_refusing_unevaluated_keyword_is_accepted(
    old: dict[str, Any], new: dict[str, Any]
) -> None:
    assert _changes(old, new) == []


def test_removing_a_keyword_that_evaluates_is_reported_when_another_contract_refuses_unevaluated() -> None:
    def contracts(widget: dict[str, Any]) -> dict[str, Any]:
        base = "https://example.invalid/"
        return {
            "w.schema.json": {"$id": f"{base}w.schema.json", **widget},
            "closed.schema.json": closed,
        }

    closed = {"$id": "https://example.invalid/closed.schema.json", "$ref": "w.schema.json", **CLOSED}
    old = contracts({"oneOf": [{"properties": A_STRING}]})
    new = contracts({})

    def refuses(schemas: dict[str, Any], instance: Any) -> bool:
        registry = Registry().with_resources(
            [(schema["$id"], DRAFT202012.create_resource(schema)) for schema in schemas.values()]
        )
        return not Draft202012Validator(closed, registry=registry).is_valid(instance)

    assert not refuses(old, {"a": "x"})
    assert refuses(new, {"a": "x"})
    reports = {report.rel_path: report for report in compare_contracts(old, new)}
    assert reports["closed.schema.json"].changes == ()
    assert [(change.rule, change.pointer) for change in reports["w.schema.json"].changes] == [
        ("evaluation-dropped", "/oneOf")
    ]


@pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf"])
def test_replacing_a_branch_that_evaluates_with_true_under_an_unevaluated_keyword_is_reported(
    keyword: str,
) -> None:
    old = {**CLOSED, keyword: [{"properties": {"a": True}}]}
    new = {**CLOSED, keyword: [True]}
    assert Draft202012Validator(old).is_valid({"a": 1})
    assert not Draft202012Validator(new).is_valid({"a": 1})
    assert _changes(old, new) == [("evaluation-dropped", f"/{keyword}/0")]


def test_replacing_a_branch_with_true_is_accepted_when_the_unevaluated_keyword_feeds_on_other_members() -> (
    None
):
    old = {**CLOSED, "allOf": [{"items": {"type": "string"}}]}
    new = {**CLOSED, "allOf": [True]}
    assert Draft202012Validator(old).is_valid(["a"])
    assert Draft202012Validator(new).is_valid(["a"])
    assert _changes(old, new) == []


@pytest.mark.parametrize(
    ("old", "new", "instance"),
    [
        ({**CLOSED, "items": {"type": "string"}}, {**CLOSED}, ["a"]),
        ({**CLOSED, "prefixItems": [{"type": "string"}]}, {**CLOSED}, ["a"]),
        ({**CLOSED, "contains": {"type": "string"}}, {**CLOSED}, ["a"]),
        ({**CLOSED_ITEMS, "additionalProperties": {"type": "string"}}, {**CLOSED_ITEMS}, {"a": "x"}),
        ({**CLOSED_ITEMS, "dependentSchemas": {"a": {}}}, {**CLOSED_ITEMS}, {"a": "x"}),
    ],
    ids=["items", "prefixItems", "contains", "additionalProperties", "dependentSchemas"],
)
def test_removing_a_keyword_that_evaluates_the_other_kind_of_member_is_accepted(
    old: dict[str, Any], new: dict[str, Any], instance: Any
) -> None:
    assert Draft202012Validator(old).is_valid(instance)
    assert Draft202012Validator(new).is_valid(instance)
    assert [change for change in _changes(old, new) if change[0] == "evaluation-dropped"] == []


def test_removing_not_never_makes_the_schema_refuse_an_old_valid_instance() -> None:
    old = {**CLOSED, "properties": A_STRING, "not": {"required": ["b"]}}
    new = {**CLOSED, "properties": A_STRING}
    assert Draft202012Validator(old).is_valid({"a": "x"})
    assert Draft202012Validator(new).is_valid({"a": "x"})
    assert not Draft202012Validator(old).is_valid({"a": "x", "b": 1})  # the old schema refused it anyway
    assert _changes(old, new) == []


@pytest.mark.parametrize("keyword", ["allOf", "anyOf"])
def test_dropping_a_property_declaration_inside_a_branch_under_an_unevaluated_keyword_is_reported(
    keyword: str,
) -> None:
    old = {**CLOSED, keyword: [{"properties": A_STRING}]}
    new = {**CLOSED, keyword: [{}]}
    assert Draft202012Validator(old).is_valid({"a": "x"})
    assert not Draft202012Validator(new).is_valid({"a": "x"})
    assert _changes(old, new) == [("property-removed", f"/{keyword}/0/properties/a")]


@pytest.mark.parametrize("keyword", ["allOf", "anyOf"])
def test_adding_a_property_declaration_inside_a_branch_under_an_unevaluated_keyword_is_accepted(
    keyword: str,
) -> None:
    old = {**CLOSED, keyword: [{"properties": A_STRING}]}
    new = {**CLOSED, keyword: [{"properties": {**A_STRING, "b": {"type": "integer"}}}]}
    assert Draft202012Validator(old).is_valid({"a": "x"})
    assert Draft202012Validator(new).is_valid({"a": "x"})
    assert Draft202012Validator(new).is_valid({"a": "x", "b": 1})
    assert _changes(old, new) == []


AMOUNT: dict[str, Any] = {
    "description": "an amount",
    "type": "object",
    "properties": {"value": {"type": "number"}, "units": {"enum": ["mm", "m"]}},
    "required": ["units"],
}
AMOUNT_USERS = [
    {"properties": {"a": {"$ref": "#/$defs/amount"}}},
    {"oneOf": [{"$ref": "#/$defs/amount"}, {"type": "string"}]},
]
BOX: dict[str, Any] = {
    "box": {
        "type": "object",
        "properties": {
            "wide": {"type": "number"},
            "narrow": {"type": "integer"},
            "a/b~c": {"type": "number"},
        },
    }
}
"""common/lib's definitions, which nested $refs point into."""


def _moved_amount(
    user: dict[str, Any],
    target: dict[str, Any],
    name: str = "amount",
    old_amount: dict[str, Any] = AMOUNT,
    fragment: str | None = None,
) -> list[tuple[str, str]]:
    """The changes when record/common's amount becomes a bare $ref to ``name`` in common/amount, which
    defines ``target``, or to ``fragment`` there when given. common/lib defines BOX for both sides."""
    old = {
        "record/common.schema.json": {"$defs": {"amount": old_amount}, **user},
        "common/lib.schema.json": {"$defs": BOX},
    }
    alias = {"$ref": f"../common/amount.schema.json#{fragment or f'/$defs/{name}'}"}
    new = {
        "record/common.schema.json": {"$defs": {"amount": alias}, **user},
        "common/amount.schema.json": {"$defs": {"amount": target}},
        "common/lib.schema.json": {"$defs": BOX},
    }
    return [
        (change.rule, change.pointer) for report in compare_contracts(old, new) for change in report.changes
    ]


@pytest.mark.parametrize("user", AMOUNT_USERS, ids=["property", "oneOf"])
def test_a_bare_ref_to_an_equal_definition_is_unchanged(user: dict[str, Any]) -> None:
    assert _moved_amount(user, {**AMOUNT, "description": "moved, and described again"}) == []


@pytest.mark.parametrize("user", AMOUNT_USERS, ids=["property", "oneOf"])
def test_a_bare_ref_to_a_definition_that_differs_in_one_keyword_is_reported(user: dict[str, Any]) -> None:
    changes = _moved_amount(user, {**AMOUNT, "required": ["units", "value"]})
    assert ("ref-changed", "/$defs/amount/$ref") in changes


@pytest.mark.parametrize("user", AMOUNT_USERS, ids=["property", "oneOf"])
def test_a_bare_ref_that_names_no_definition_is_reported(user: dict[str, Any]) -> None:
    assert _moved_amount(user, AMOUNT, name="missing") == [("ref-unresolved", "/$defs/amount/$ref")]


@pytest.mark.parametrize(("before", "after"), [(True, 1), (1, True), (1, 1.0), (0, False)])
def test_a_bare_ref_to_a_target_whose_value_differs_in_json_type_is_reported(before: Any, after: Any) -> None:
    """Python's == says True == 1 == 1.0; as JSON they are different values."""
    old_amount = {**AMOUNT, "properties": {**AMOUNT["properties"], "flag": {"const": before}}}
    target = {**AMOUNT, "properties": {**AMOUNT["properties"], "flag": {"const": after}}}
    changes = _moved_amount({}, target, old_amount=old_amount)
    assert ("ref-changed", "/$defs/amount/$ref") in changes


@pytest.mark.parametrize(
    ("old", "new", "rule", "pointer"),
    [
        ({"const": True}, {"const": 1}, "const-changed", "/const"),
        ({"const": 1}, {"const": 1.0}, "const-changed", "/const"),
        ({"enum": [True, "a"]}, {"enum": [1, "a"]}, "enum-value-removed", "/enum"),
        ({"not": {"const": False}}, {"not": {"const": 0}}, "unproven-change", "/not"),
    ],
)
def test_an_inline_value_that_differs_in_json_type_is_reported(
    old: dict[str, Any], new: dict[str, Any], rule: str, pointer: str
) -> None:
    assert [(change.rule, change.pointer) for change in compare(old, new)] == [(rule, pointer)]


def _moved_inline(target: dict[str, Any], fragment: str = "/$defs/amount") -> list[tuple[str, str]]:
    """The changes when record/widget's inline property ``a``, AMOUNT, becomes a bare $ref to
    ``fragment`` in common/amount, which defines ``target``."""
    old = {"record/widget.schema.json": {"type": "object", "properties": {"a": AMOUNT}}}
    alias = {"$ref": f"../common/amount.schema.json#{fragment}"}
    new = {
        "record/widget.schema.json": {"type": "object", "properties": {"a": alias}},
        "common/amount.schema.json": {"$defs": {"amount": target}},
    }
    return [
        (change.rule, change.pointer) for report in compare_contracts(old, new) for change in report.changes
    ]


def test_an_inline_schema_replaced_by_a_bare_ref_to_an_equal_definition_is_unchanged() -> None:
    assert _moved_inline({**AMOUNT, "description": "moved"}) == []


def test_an_inline_schema_replaced_by_a_bare_ref_to_a_different_definition_is_reported() -> None:
    changes = _moved_inline({**AMOUNT, "required": ["units", "value"]})
    assert ("ref-changed", "/properties/a/$ref") in changes


def test_an_inline_schema_replaced_by_a_dangling_bare_ref_is_reported() -> None:
    assert _moved_inline(AMOUNT, "/$defs/missing") == [("ref-unresolved", "/properties/a/$ref")]


def test_a_bare_ref_to_a_narrower_nested_target_is_reported() -> None:
    """The $refs inside both sides point into one definition, common/lib's box, at different properties:
    the old amount's value is box's number, the target's is box's integer."""
    old_amount = {
        **AMOUNT,
        "properties": {
            **AMOUNT["properties"],
            "value": {"$ref": "../common/lib.schema.json#/$defs/box/properties/wide"},
        },
    }
    target = {
        **AMOUNT,
        "properties": {
            **AMOUNT["properties"],
            "value": {"$ref": "lib.schema.json#/$defs/box/properties/narrow"},
        },
    }
    changes = _moved_amount({}, target, old_amount=old_amount)
    assert ("ref-changed", "/$defs/amount/$ref") in changes


def test_a_bare_ref_to_an_equal_nested_target_is_unchanged() -> None:
    """The alias names a property inside a definition, with an RFC 6901 escaped name."""
    new = {
        "record/widget.schema.json": {
            "$defs": {"n": {"$ref": "../common/lib.schema.json#/$defs/box/properties/a~1b~0c"}}
        },
        "common/lib.schema.json": {"$defs": BOX},
    }
    old = {"record/widget.schema.json": {"$defs": {"n": {"type": "number", "description": "n"}}}}
    assert [change.rule for report in compare_contracts(old, new) for change in report.changes] == []


def test_a_bare_ref_to_a_dangling_nested_target_is_reported() -> None:
    changes = _moved_amount({}, AMOUNT, fragment="/$defs/amount/properties/missing")
    assert changes == [("ref-unresolved", "/$defs/amount/$ref")]


def _aliased_branch(index: str) -> list[tuple[str, str]]:
    """The changes when record/widget's ``n``, a number, becomes a bare $ref to branch ``index`` of an
    eleven-branch anyOf in common/lib, whose every branch is a number."""
    branches = [{"type": "number"}] * 11
    old = {"record/widget.schema.json": {"$defs": {"n": {"type": "number"}}}}
    new = {
        "record/widget.schema.json": {
            "$defs": {"n": {"$ref": f"../common/lib.schema.json#/$defs/any/anyOf/{index}"}}
        },
        "common/lib.schema.json": {"$defs": {"any": {"anyOf": branches}}},
    }
    return [
        (change.rule, change.pointer) for report in compare_contracts(old, new) for change in report.changes
    ]


@pytest.mark.parametrize("index", ["0", "10"])
def test_a_bare_ref_to_an_array_index_resolves(index: str) -> None:
    assert _aliased_branch(index) == []


@pytest.mark.parametrize("index", ["00", "01", "-1"])
def test_a_bare_ref_to_an_index_outside_rfc_6901_is_dangling(index: str) -> None:
    """An RFC 6901 array index is 0 or digits without a leading zero, as Ajv reads it."""
    assert _aliased_branch(index) == [("ref-unresolved", "/$defs/n/$ref")]


def test_an_equal_alias_under_not_is_reported_as_a_change() -> None:
    """A limit, pinned so that changing it is deliberate: the equal-definition exemption doesn't reach
    under ``not``, a strict keyword that must match, so an equivalent alias there is reported."""
    old = {"record/widget.schema.json": {"not": {"type": "string"}}}
    new = {
        "record/widget.schema.json": {"not": {"$ref": "../common/lib.schema.json#/$defs/s"}},
        "common/lib.schema.json": {"$defs": {"s": {"type": "string"}}},
    }
    changes = [
        (change.rule, change.pointer) for report in compare_contracts(old, new) for change in report.changes
    ]
    assert changes == [("unproven-change", "/not")]


@pytest.mark.parametrize(
    ("before", "target", "rule"),
    [(True, True, "schema-constrained"), ({}, True, "ref-changed")],
    ids=["boolean-old", "boolean-target"],
)
def test_an_equal_alias_with_a_boolean_schema_is_reported_as_a_change(
    before: Any, target: Any, rule: str
) -> None:
    """A limit, pinned so that changing it is deliberate: the exemption compares object schemas only,
    so ``true`` or ``{}`` replaced by a bare $ref to ``true`` is reported."""
    old = {"record/widget.schema.json": {"type": "object", "properties": {"a": before}}}
    new = {
        "record/widget.schema.json": {
            "type": "object",
            "properties": {"a": {"$ref": "../common/lib.schema.json#/$defs/anything"}},
        },
        "common/lib.schema.json": {"$defs": {"anything": target}},
    }
    changes = [
        (change.rule, change.pointer) for report in compare_contracts(old, new) for change in report.changes
    ]
    assert [change_rule for change_rule, _ in changes] == [rule]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _write_contract(repo: Path, schema: dict[str, Any]) -> None:
    path = repo / SCHEMAS_OUT / "record" / "widget.schema.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(schema))


@pytest.fixture
def released_repo(tmp_path: Path) -> Path:
    """A repository whose published record/widget.schema.json was released as v1.0.0."""
    return _released(tmp_path, "1.0.0")


def _released(repo: Path, version: str) -> Path:
    """``repo`` with record/widget.schema.json at ``version``, committed and tagged ``v<version>``."""
    _git(repo, "init", "-q")
    _write_contract(repo, {"$id": WIDGET_ID, "x-version": version, **OBJECT})
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "release")
    _git(repo, "tag", f"v{version}")
    return repo


def test_a_breaking_change_needs_a_major_bump_over_the_release_tag(released_repo: Path) -> None:
    assert last_release_tag(released_repo) == "v1.0.0"
    breaking = {"$id": WIDGET_ID, **_with(required=["name", "kind"])}

    _write_contract(released_repo, {**breaking, "x-version": "1.1.0"})
    [report] = check_against(released_repo, "v1.0.0")
    assert not report.allowed
    assert [change.rule for change in report.changes] == ["required-added"]

    _write_contract(released_repo, {**breaking, "x-version": "2.0.0"})
    [report] = check_against(released_repo, "v1.0.0")
    assert report.allowed


def test_a_breaking_change_on_a_0x_contract_needs_a_minor_bump_over_the_release_tag(tmp_path: Path) -> None:
    """Below 1.0 a higher minor announces a break (semver §4; ADR-0026, cut 13), and a patch doesn't."""
    repo = _released(tmp_path, "0.2.0")
    breaking = {"$id": WIDGET_ID, **_with(required=["name", "kind"])}

    _write_contract(repo, {**breaking, "x-version": "0.2.1"})
    [report] = check_against(repo, "v0.2.0")
    assert not report.allowed
    assert [change.rule for change in report.changes] == ["required-added"]

    _write_contract(repo, {**breaking, "x-version": "0.3.0"})
    [report] = check_against(repo, "v0.2.0")
    assert report.allowed


@pytest.mark.parametrize(
    ("old", "new", "allowed"),
    [
        ("0.2.0", "0.3.0", True),
        ("0.2.5", "0.10.0", True),
        ("0.2.0", "1.0.0", True),
        ("0.2.0", "0.2.1", False),
        ("0.3.0", "0.2.0", False),
        ("1.0.0", "1.1.0", False),
        ("1.4.0", "2.0.0", True),
        ("1.0.0", "0.9.0", False),
        ("0.2.0", None, False),
    ],
)
def test_a_break_is_announced_by_a_major_bump_or_a_minor_bump_below_1_0(
    old: str, new: str | None, allowed: bool
) -> None:
    change = BreakingChange("/required", "required-added", "kind")
    assert ContractReport("record/widget.schema.json", old, new, (change,)).allowed is allowed


def test_removing_a_released_contract_is_breaking(released_repo: Path) -> None:
    (released_repo / SCHEMAS_OUT / "record" / "widget.schema.json").unlink()
    (released_repo / SCHEMAS_OUT / "record" / "other.schema.json").write_text(
        json.dumps({"$id": "https://example.invalid/other.schema.json", **OBJECT})
    )
    [report] = check_against(released_repo, "v1.0.0")
    assert not report.allowed
    assert [change.rule for change in report.changes] == ["schema-removed"]


def test_no_release_tag_means_nothing_to_compare(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
    assert last_release_tag(tmp_path) is None
