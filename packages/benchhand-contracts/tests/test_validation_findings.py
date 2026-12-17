# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings of ``violations``, word for word, for every keyword the contracts use and a few they don't.

jsonschema-rs judges, and ``_rs_errors`` words and orders its errors as ``jsonschema`` 4 did, so the findings that
callers and their tests know stay the same: each expected tuple below is what the engine before jsonschema-rs gave
(``pointer``, the ``schema_path`` after its ``$id``, ``message``, ``missing``, ``quote``), in its order.
"""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations
from referencing import Registry, Resource

SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/test/findings.schema.json"
_BODY: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {"enum": ["a", "b"]},
        "tag": {"const": "fixed"},
        "name": {"$ref": "#/$defs/name"},
        "short": {"type": "string", "minLength": 1},
        "mid": {"type": "string", "minLength": 3, "maxLength": 4},
        "empty": {"type": "string", "maxLength": 0},
        "list": {
            "type": "array",
            "minItems": 1,
            "maxItems": 2,
            "uniqueItems": True,
            "items": {"type": ["integer", "null"]},
        },
        "none": {"type": "array", "maxItems": 0},
        "few": {"type": "array", "minItems": 2},
        "num": {
            "type": "number",
            "minimum": 1,
            "maximum": 5,
            "exclusiveMinimum": 0,
            "exclusiveMaximum": 9,
            "multipleOf": 0.5,
        },
        "any": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        "one": {"oneOf": [{"type": "integer"}, {"type": "number", "minimum": 0}]},
        "pinned": {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {"k": {"const": "x"}, "v": {"type": "integer"}},
                    "required": ["k"],
                },
                {
                    "type": "object",
                    "properties": {"k": {"const": "y"}, "v": {"type": "string"}},
                    "required": ["k"],
                },
            ]
        },
        "negated": {"not": {"type": "string"}},
        "conditional": {"if": {"required": ["a"]}, "then": {"required": ["b"]}, "else": {"required": ["c"]}},
        "needs": {"dependentRequired": {"a": ["x", "y"], "b": ["x"]}},
        "when": {"dependentSchemas": {"p": {"required": ["q"]}}},
        "props1": {"minProperties": 1},
        "props2": {"minProperties": 2, "maxProperties": 3},
        "noprops": {"maxProperties": 0},
        "closed": {"type": "object", "properties": {"ok": {}}, "additionalProperties": False},
        "patterned": {"patternProperties": {"^x-": {"type": "integer"}}, "additionalProperties": False},
        "typed": {"additionalProperties": {"type": "integer"}},
        "keys": {"propertyNames": {"pattern": "^[a-z]+$"}},
        "has": {"contains": {"type": "string"}},
        "hasmin": {"contains": {"type": "string"}, "minContains": 2},
        "hasmax": {"contains": {"type": "string"}, "maxContains": 1},
        "pair": {"prefixItems": [{"type": "integer"}, {"type": "string"}], "items": {"type": "boolean"}},
        "never": False,
        "all": {"allOf": [{"required": ["m"]}, {"required": ["n"]}]},
    },
    "required": ["kind"],
    "$defs": {"name": {"type": "string", "pattern": "^[a-z][a-z0-9-]*$"}},
}
SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_ID,
    **_BODY,
}

Finding = tuple[str, str, str, "str | None", "str | None"]
CASES: list[tuple[str, Any, list[Finding]]] = [
    (
        "type_many",
        {"kind": "a", "list": [1, "x"], "short": 3},
        [
            ("/short", "/properties/short/type", "3 is not of type 'string'", None, "3"),
            ("/list/1", "/properties/list/items/type", "'x' is not of type 'integer', 'null'", None, '"x"'),
        ],
    ),
    (
        "required",
        {},
        [
            ("", "/required", "'kind' is a required property", "kind", None),
        ],
    ),
    (
        "required_many_enum_const",
        {"kind": "c", "tag": "other"},
        [
            ("/tag", "/properties/tag/const", "'fixed' was expected", None, '"other"'),
            ("/kind", "/properties/kind/enum", "'c' is not one of ['a', 'b']", None, '"c"'),
        ],
    ),
    (
        "ref_pattern",
        {"kind": "a", "name": "Bad"},
        [
            ("/name", "/$defs/name/pattern", "'Bad' does not match '^[a-z][a-z0-9-]*$'", None, '"Bad"'),
        ],
    ),
    (
        "ref_pattern_newline",
        {"kind": "a", "name": "bad\n"},
        [
            ("/name", "/$defs/name/pattern", "'bad\\n' does not match '^[a-z][a-z0-9-]*$'", None, '"bad\\n"'),
        ],
    ),
    (
        "length",
        {"kind": "a", "short": "", "mid": "ab", "empty": "x"},
        [
            ("/short", "/properties/short/minLength", "'' should be non-empty", None, '""'),
            ("/empty", "/properties/empty/maxLength", "'x' is expected to be empty", None, '"x"'),
            ("/mid", "/properties/mid/minLength", "'ab' is too short", None, '"ab"'),
        ],
    ),
    (
        "long",
        {"kind": "a", "mid": "abcde"},
        [
            ("/mid", "/properties/mid/maxLength", "'abcde' is too long", None, '"abcde"'),
        ],
    ),
    (
        "items",
        {"kind": "a", "list": [], "none": [1], "few": [1]},
        [
            ("/none", "/properties/none/maxItems", "[1] is expected to be empty", None, None),
            ("/few", "/properties/few/minItems", "[1] is too short", None, None),
            ("/list", "/properties/list/minItems", "[] should be non-empty", None, None),
        ],
    ),
    (
        "items_long",
        {"kind": "a", "list": [1, 1, 2]},
        [
            ("/list", "/properties/list/maxItems", "[1, 1, 2] is too long", None, None),
            ("/list", "/properties/list/uniqueItems", "[1, 1, 2] has non-unique elements", None, None),
        ],
    ),
    (
        "numbers",
        {"kind": "a", "num": 0.3},
        [
            ("/num", "/properties/num/minimum", "0.3 is less than the minimum of 1", None, "0.3"),
            ("/num", "/properties/num/multipleOf", "0.3 is not a multiple of 0.5", None, "0.3"),
        ],
    ),
    (
        "numbers_big",
        {"kind": "a", "num": 9.5},
        [
            ("/num", "/properties/num/maximum", "9.5 is greater than the maximum of 5", None, "9.5"),
            (
                "/num",
                "/properties/num/exclusiveMaximum",
                "9.5 is greater than or equal to the maximum of 9",
                None,
                "9.5",
            ),
        ],
    ),
    (
        "numbers_zero",
        {"kind": "a", "num": 0},
        [
            ("/num", "/properties/num/minimum", "0 is less than the minimum of 1", None, "0"),
            (
                "/num",
                "/properties/num/exclusiveMinimum",
                "0 is less than or equal to the minimum of 0",
                None,
                "0",
            ),
        ],
    ),
    (
        "any",
        {"kind": "a", "any": [1]},
        [
            ("/any", "/properties/any/anyOf", "[1] is not valid under any of the given schemas", None, None),
        ],
    ),
    (
        "one_none",
        {"kind": "a", "one": "x"},
        [
            ("/one", "/properties/one/oneOf", "'x' is not valid under any of the given schemas", None, '"x"'),
        ],
    ),
    (
        "one_both",
        {"kind": "a", "one": 3},
        [
            (
                "/one",
                "/properties/one/oneOf",
                "3 is valid under each of {'type': 'number', 'minimum': 0}, {'type': 'integer'}",
                None,
                "3",
            ),
        ],
    ),
    (
        # The one deliberate change from the engine before: its best_match reported the branch that k rules out
        # ("/pinned/k", "'y' was expected"); the report is now the branch that k picks, where v is the error.
        "pinned_x",
        {"kind": "a", "pinned": {"k": "x", "v": "s"}},
        [
            (
                "/pinned/v",
                "/properties/pinned/oneOf/0/properties/v/type",
                "'s' is not of type 'integer'",
                None,
                '"s"',
            ),
        ],
    ),
    (
        "pinned_none",
        {"kind": "a", "pinned": {"k": "z"}},
        [
            (
                "/pinned",
                "/properties/pinned/oneOf",
                "{'k': 'z'} is not valid under any of the given schemas",
                None,
                None,
            ),
        ],
    ),
    (
        "not",
        {"kind": "a", "negated": "s"},
        [
            (
                "/negated",
                "/properties/negated/not",
                "'s' should not be valid under {'type': 'string'}",
                None,
                '"s"',
            ),
        ],
    ),
    (
        "if_then",
        {"kind": "a", "conditional": {"a": 1}},
        [
            (
                "/conditional",
                "/properties/conditional/then/required",
                "'b' is a required property",
                "b",
                None,
            ),
        ],
    ),
    (
        "if_else",
        {"kind": "a", "conditional": {}},
        [
            (
                "/conditional",
                "/properties/conditional/else/required",
                "'c' is a required property",
                "c",
                None,
            ),
        ],
    ),
    (
        "dependent_required",
        {"kind": "a", "needs": {"a": 1, "b": 1}},
        [
            ("/needs", "/properties/needs/dependentRequired", "'x' is a dependency of 'a'", None, None),
            ("/needs", "/properties/needs/dependentRequired", "'y' is a dependency of 'a'", None, None),
            ("/needs", "/properties/needs/dependentRequired", "'x' is a dependency of 'b'", None, None),
        ],
    ),
    (
        "dependent_schemas",
        {"kind": "a", "when": {"p": 1}},
        [
            (
                "/when",
                "/properties/when/dependentSchemas/p/required",
                "'q' is a required property",
                "q",
                None,
            ),
        ],
    ),
    (
        "min_properties",
        {"kind": "a", "props1": {}, "props2": {"a": 1}},
        [
            (
                "/props2",
                "/properties/props2/minProperties",
                "{'a': 1} does not have enough properties",
                None,
                None,
            ),
            ("/props1", "/properties/props1/minProperties", "{} should be non-empty", None, None),
        ],
    ),
    (
        "max_properties",
        {"kind": "a", "props2": {"a": 1, "b": 1, "c": 1, "d": 1}, "noprops": {"a": 1}},
        [
            (
                "/props2",
                "/properties/props2/maxProperties",
                "{'a': 1, 'b': 1, 'c': 1, 'd': 1} has too many properties",
                None,
                None,
            ),
            ("/noprops", "/properties/noprops/maxProperties", "{'a': 1} is expected to be empty", None, None),
        ],
    ),
    (
        "closed",
        {"kind": "a", "closed": {"ok": 1, "z": 1, "y": 1}},
        [
            (
                "/closed",
                "/properties/closed/additionalProperties",
                "Additional properties are not allowed ('y', 'z' were unexpected)",
                None,
                None,
            ),
        ],
    ),
    (
        "closed_one",
        {"kind": "a", "closed": {"z": 1}},
        [
            (
                "/closed",
                "/properties/closed/additionalProperties",
                "Additional properties are not allowed ('z' was unexpected)",
                None,
                None,
            ),
        ],
    ),
    (
        "patterned",
        {"kind": "a", "patterned": {"x-a": "s", "other": 1}},
        [
            (
                "/patterned",
                "/properties/patterned/additionalProperties",
                "'other' does not match any of the regexes: '^x-'",
                None,
                None,
            ),
            (
                "/patterned/x-a",
                "/properties/patterned/patternProperties/^x-/type",
                "'s' is not of type 'integer'",
                None,
                '"s"',
            ),
        ],
    ),
    (
        "typed",
        {"kind": "a", "typed": {"a": "s", "b": 1, "c": "t"}},
        [
            (
                "/typed/c",
                "/properties/typed/additionalProperties/type",
                "'t' is not of type 'integer'",
                None,
                '"t"',
            ),
            (
                "/typed/a",
                "/properties/typed/additionalProperties/type",
                "'s' is not of type 'integer'",
                None,
                '"s"',
            ),
        ],
    ),
    (
        "keys",
        {"kind": "a", "keys": {"Bad": 1, "ok": 1, "Worse!": 1}},
        [
            (
                "/keys/Bad",
                "/properties/keys/propertyNames/pattern",
                "'Bad' does not match '^[a-z]+$'",
                None,
                None,
            ),
            (
                "/keys/Worse!",
                "/properties/keys/propertyNames/pattern",
                "'Worse!' does not match '^[a-z]+$'",
                None,
                None,
            ),
        ],
    ),
    (
        "contains_none",
        {"kind": "a", "has": [1]},
        [
            (
                "/has",
                "/properties/has/contains",
                "[1] does not contain items matching the given schema",
                None,
                None,
            ),
        ],
    ),
    (
        "contains_few",
        {"kind": "a", "hasmin": ["a", 1]},
        [
            (
                "/hasmin",
                "/properties/hasmin/minContains",
                "Too few items match the given schema (expected at least 2 but only 1 matched)",
                None,
                None,
            ),
        ],
    ),
    (
        "contains_many",
        {"kind": "a", "hasmax": ["a", "b"]},
        [
            (
                "/hasmax",
                "/properties/hasmax/maxContains",
                "Too many items match the given schema (expected at most 1)",
                None,
                None,
            ),
        ],
    ),
    (
        "prefix",
        {"kind": "a", "pair": ["x", 2, "y"]},
        [
            ("/pair/2", "/properties/pair/items/type", "'y' is not of type 'boolean'", None, '"y"'),
            ("/pair/0", "/properties/pair/prefixItems/0/type", "'x' is not of type 'integer'", None, '"x"'),
            ("/pair/1", "/properties/pair/prefixItems/1/type", "2 is not of type 'string'", None, "2"),
        ],
    ),
    (
        "never",
        {"kind": "a", "never": 1},
        [
            ("", "", "False schema does not allow 1", None, "1"),
        ],
    ),
    (
        "all",
        {"kind": "a", "all": {}},
        [
            ("/all", "/properties/all/allOf/0/required", "'m' is a required property", "m", None),
            ("/all", "/properties/all/allOf/1/required", "'n' is a required property", "n", None),
        ],
    ),
    (
        "whole_not_object",
        [],
        [
            ("", "/type", "[] is not of type 'object'", None, None),
        ],
    ),
    (
        "two_places",
        {"kind": "x", "short": 1, "name": 3},
        [
            ("/short", "/properties/short/type", "1 is not of type 'string'", None, "1"),
            ("/kind", "/properties/kind/enum", "'x' is not one of ['a', 'b']", None, '"x"'),
            ("/name", "/$defs/name/type", "3 is not of type 'string'", None, "3"),
        ],
    ),
    (
        "many_items",
        {"kind": "a", "list": [{"a": 1}, "s", None, True]},
        [
            ("/list", "/properties/list/maxItems", "[{'a': 1}, 's', None, True] is too long", None, None),
            (
                "/list/0",
                "/properties/list/items/type",
                "{'a': 1} is not of type 'integer', 'null'",
                None,
                None,
            ),
            ("/list/1", "/properties/list/items/type", "'s' is not of type 'integer', 'null'", None, '"s"'),
            ("/list/3", "/properties/list/items/type", "True is not of type 'integer', 'null'", None, "true"),
        ],
    ),
]


@pytest.mark.parametrize(
    ("instance", "expected"), [case[1:] for case in CASES], ids=[case[0] for case in CASES]
)
def test_a_violation_has_the_text_the_findings_have_always_had(
    instance: Any, expected: list[Finding]
) -> None:
    registry = Registry().with_resource(SCHEMA_ID, Resource.from_contents(SCHEMA))
    found = violations(SCHEMA_ID, instance, registry=registry)
    assert [
        (v.pointer, v.schema_path.partition("#")[2], v.message, v.missing, v.quote) for v in found
    ] == expected
