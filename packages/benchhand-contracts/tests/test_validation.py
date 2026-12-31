# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Runtime validation in benchhand_contracts.validation: a violation is typed and points at the bad value."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterator
from importlib.resources import files
from typing import Any, SupportsIndex

import pytest
from benchhand_contracts import (
    ContractViolation,
    UnknownSchemaError,
    schema_at,
    validate,
    validation,
    violations,
)
from benchhand_contracts._legacy_engine import LegacyValidator
from benchhand_contracts.validation import ContractValidator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

CONTRACTS = "https://benchhand.dev/contracts/"
MANIFEST_ID = f"{CONTRACTS}provider/manifest.schema.json"
HOOK_KIND_ID = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/HookKind"


def _schema_text(rel_path: str) -> str:
    return (files("benchhand_contracts") / "schemas" / rel_path).read_text(encoding="utf-8")


def _resolve(document: Any, pointer: str) -> Any:
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        document = document[int(part)] if isinstance(document, list) else document[part]
    return document


def _manifest_example() -> dict[str, Any]:
    return copy.deepcopy(json.loads(_schema_text("provider/manifest.schema.json"))["examples"][0])


def test_a_valid_instance_passes() -> None:
    validate(MANIFEST_ID, _manifest_example())
    validate(HOOK_KIND_ID, "kernel")


def test_a_violation_carries_the_instance_pointer_and_schema_path() -> None:
    manifest = _manifest_example()
    manifest["hooks"][0]["kind"] = "nonsense"
    with pytest.raises(ContractViolation) as caught:
        validate(MANIFEST_ID, manifest)
    assert caught.value.schema_id == MANIFEST_ID
    assert caught.value.pointer == "/hooks/0/kind"
    # schema_path is where the failing keyword is, past the $ref that led to it.
    resource, _, pointer = caught.value.schema_path.partition("#")
    protocol = json.loads(_schema_text("provider/protocol.schema.json"))
    assert resource == f"{CONTRACTS}provider/protocol.schema.json"
    assert _resolve(protocol, pointer) is protocol["$defs"]["HookKind"]["enum"]


def test_violations_lists_every_violation_with_the_most_relevant_first() -> None:
    manifest = _manifest_example()
    del manifest["name"]
    manifest["hooks"][0]["kind"] = "nonsense"
    found = violations(MANIFEST_ID, manifest)
    assert {violation.pointer for violation in found} == {"", "/hooks/0/kind"}
    with pytest.raises(ContractViolation) as caught:
        validate(MANIFEST_ID, manifest)
    assert (caught.value.pointer, caught.value.message) == (found[0].pointer, found[0].message)
    assert violations(MANIFEST_ID, _manifest_example()) == []


def test_of_two_violations_at_one_place_the_first_keyword_is_reported() -> None:
    # {"extra": 1, "path": ...} breaks both additionalProperties and required at the root. The validator reports
    # the keyword that comes first in the schema, so the published keyword order is part of the diagnostic. The
    # path keeps the finding's if/then (no path and no argument needs a subject) out of the comparison.
    finding_id = f"{CONTRACTS}common/finding.schema.json"
    instance = {"extra": 1, "path": "hw/product.yaml"}
    with pytest.raises(ContractViolation) as caught:
        validate(finding_id, instance)
    assert caught.value.pointer == ""
    assert caught.value.schema_path == f"{finding_id}#/additionalProperties"
    paths = [violation.schema_path.partition("#")[2] for violation in violations(finding_id, instance)]
    assert paths[0] == "/additionalProperties"
    assert set(paths[1:]) == {"/required"}


def test_an_unknown_schema_id_is_an_error() -> None:
    with pytest.raises(UnknownSchemaError):
        validate(f"{MANIFEST_ID}#/$defs/NoSuchDefinition", {})


def test_a_oneof_violation_is_listed_once() -> None:
    gate = {"kind": "gate", "status": "provisional", "gate": "layout_freeze", "stage": "nowhere"}
    front = {"id": "DR-021", "title": "Layout freeze", "date": "2026-11-21", **gate}
    found = violations(f"{CONTRACTS}record/decision.schema.json", front)
    listed = [(violation.pointer, violation.schema_path, violation.message) for violation in found]
    assert len(listed) == len(set(listed)) >= 1


def _uv_manifest(**environment: Any) -> dict[str, Any]:
    manifest = _manifest_example()
    assert manifest["environment"]["kind"] == "uv"
    manifest["environment"].update(environment)
    return manifest


def test_a_oneof_tie_descends_into_the_branch_that_its_kind_const_picks() -> None:
    # lock is in both the uv and the freecad branch, so best_match alone ties them and stops at the oneOf.
    manifest = _uv_manifest(lock={"path": "../requirements.txt", "sha256": "0" * 64})
    found = violations(MANIFEST_ID, manifest)
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("/environment/lock/path", f"{CONTRACTS}common/finding.schema.json#/$defs/ProjectPath/not")
    ]


def test_a_oneof_whose_kind_picks_no_branch_is_reported_at_the_oneof() -> None:
    manifest = _uv_manifest(kind="conda", lock={"path": "../requirements.txt", "sha256": "0" * 64})
    found = violations(MANIFEST_ID, manifest)
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("/environment", f"{MANIFEST_ID}#/properties/environment/oneOf")
    ]


def test_a_oneof_tie_without_a_const_discriminator_is_reported_at_the_oneof() -> None:
    # Neither branch of quantity pins a property: a quantity with no value and no bounds fails both at its root.
    quantity = f"{CONTRACTS}common/quantity.schema.json#/$defs/quantity"
    found = violations(quantity, {"units": "mm"})
    assert [(violation.pointer, violation.schema_path) for violation in found] == [("", f"{quantity}/oneOf")]


def test_a_oneof_tie_follows_a_branch_ref_to_its_discriminator() -> None:
    # fact_open's branches are bare $refs; only fact_unknown pins status to unknown, and both fail at /reason.
    common = f"{CONTRACTS}record/common.schema.json"
    found = violations(f"{common}#/$defs/fact_open", {"status": "unknown", "reason": 7})
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("/reason", f"{common}#/$defs/text/type")
    ]


SYNTHETIC = f"{CONTRACTS}test/synthetic.schema.json"


def _synthetic_document(schema: dict[str, Any]) -> dict[str, Any]:
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": SYNTHETIC, **schema}


@pytest.fixture
def synthetic(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[dict[str, Any]], str]]:
    """Package one more contract, at SYNTHETIC, for a schema shape no shipped contract has."""
    packaged = validation._registry()

    def register(schema: dict[str, Any]) -> str:
        registry = packaged.with_resource(SYNTHETIC, Resource.from_contents(_synthetic_document(schema)))
        monkeypatch.setattr(validation, "_registry", lambda: registry)
        validation._validator.cache_clear()
        return SYNTHETIC

    yield register
    validation._validator.cache_clear()


def _found(schema_id: str, instance: Any) -> list[tuple[str, str]]:
    return [(violation.pointer, violation.schema_path) for violation in violations(schema_id, instance)]


def _tagged(tags: dict[str, Any]) -> dict[str, Any]:
    # Each branch fails at /n/m alike, deeper than any tag, so best_match alone stops at the oneOf.
    nested = {"type": "object", "properties": {"m": {"type": "string"}}}
    return {
        "type": "object",
        "properties": {**{name: {"const": value} for name, value in tags.items()}, "n": nested},
    }


def test_a_oneof_with_a_false_branch_and_no_discriminator_is_reported_at_the_oneof(
    synthetic: Callable[[dict[str, Any]], str],
) -> None:
    schema_id = synthetic({"oneOf": [False, {"required": ["x"]}]})
    assert _found(schema_id, {}) == [("", f"{SYNTHETIC}#/oneOf")]


def test_consts_equal_as_json_numbers_pick_no_branch(synthetic: Callable[[dict[str, Any]], str]) -> None:
    # JSON Schema reads 1 and 1.0 as one value, so the tag v doesn't tell the branches apart.
    schema_id = synthetic({"oneOf": [_tagged({"v": 1}), _tagged({"v": 1.0})]})
    assert _found(schema_id, {"v": 1, "n": {"m": 7}}) == [("", f"{SYNTHETIC}#/oneOf")]


def test_tags_that_pick_different_branches_pick_none(synthetic: Callable[[dict[str, Any]], str]) -> None:
    schema_id = synthetic({"oneOf": [_tagged({"a": "x", "b": "y"}), _tagged({"a": "z", "b": "w"})]})
    assert _found(schema_id, {"a": "x", "b": "w", "n": {"m": 7}}) == [("", f"{SYNTHETIC}#/oneOf")]


def test_tags_that_together_pick_one_branch_descend_into_it(
    synthetic: Callable[[dict[str, Any]], str],
) -> None:
    schema_id = synthetic({"oneOf": [_tagged({"a": "x", "b": "y"}), _tagged({"a": "x", "b": "w"})]})
    assert _found(schema_id, {"a": "x", "b": "w", "n": {"m": 7}}) == [
        ("/n/m", f"{SYNTHETIC}#/oneOf/1/properties/n/properties/m/type")
    ]


def test_a_map_key_in_the_branch_a_discriminator_picks_is_in_the_pointer(
    synthetic: Callable[[dict[str, Any]], str],
) -> None:
    # Each branch gets its own entries dict: a violation's schema_path is found by the subschema's identity.
    branches = [
        {
            "type": "object",
            "properties": {
                "kind": {"const": kind},
                "entries": {"type": "object", "additionalProperties": {"type": "integer"}},
            },
        }
        for kind in "ab"
    ]
    schema_id = synthetic({"oneOf": branches})
    assert _found(schema_id, {"kind": "a", "entries": {"hidden~/key": "bad"}}) == [
        ("/entries/hidden~0~1key", f"{SYNTHETIC}#/oneOf/0/properties/entries/additionalProperties/type")
    ]


def test_a_ref_cycle_behind_a_branch_pins_nothing_and_ends() -> None:
    document = _synthetic_document({"$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}})
    resolver = Registry().with_resource(SYNTHETIC, Resource.from_contents(document)).resolver(SYNTHETIC)
    assert validation._pinned_properties({"$ref": "#/$defs/a"}, resolver) == {}


def test_violations_with_an_explicit_registry_judge_its_schemas_and_leave_the_default_alone() -> None:
    """A generator judges schemas it has just written: here record/common's text is an integer."""
    common = f"{CONTRACTS}record/common.schema.json"
    changed = json.loads(_schema_text("record/common.schema.json"))
    changed["$defs"]["text"] = {"type": "integer"}
    fresh = Registry().with_resource(common, Resource.from_contents(changed))
    text = f"{common}#/$defs/text"

    assert [(v.pointer, v.schema_path) for v in violations(text, "words", registry=fresh)] == [
        ("", f"{common}#/$defs/text/type")
    ]
    assert violations(text, 7, registry=fresh) == []
    assert [v.message for v in violations(text, "\ud800", registry=fresh)] == [validation.I_JSON_RULE]
    assert violations(text, "words") == []
    assert [v.schema_path for v in violations(text, 7)] == [f"{common}#/$defs/text/type"]


def test_schema_at_returns_the_subschema_a_violation_names() -> None:
    manifest = _manifest_example()
    manifest["name"] = 7
    location, _, keyword = violations(MANIFEST_ID, manifest)[0].schema_path.rpartition("/")

    assert keyword in schema_at(location)
    assert schema_at(HOOK_KIND_ID) == _resolve(
        json.loads(_schema_text("provider/protocol.schema.json")), "/$defs/HookKind"
    )


def test_schema_at_returns_a_copy_that_validation_does_not_see() -> None:
    schema_at(HOOK_KIND_ID).clear()

    with pytest.raises(ContractViolation):
        validate(HOOK_KIND_ID, "not-a-hook-kind")


def test_schema_at_an_unknown_id_is_an_error() -> None:
    with pytest.raises(UnknownSchemaError):
        schema_at(f"{CONTRACTS}nothing.schema.json")
    with pytest.raises(UnknownSchemaError):
        schema_at(f"{HOOK_KIND_ID}/no/such/part")
    with pytest.raises(UnknownSchemaError):
        schema_at(f"{CONTRACTS}provider/settings.schema.json#/$defs/PinnedManifest/required/not-an-index")


SETTINGS_ID = f"{CONTRACTS}provider/settings.schema.json"
ROOT_SPELLINGS = {
    "the-id": SETTINGS_ID,
    "a-trailing-hash": SETTINGS_ID + "#",
    "an-upper-case-scheme": "HTTPS" + SETTINGS_ID.removeprefix("https") + "#",
    "an-empty-query": SETTINGS_ID + "?#",
    "empty-parameters": SETTINGS_ID + ";#",
    "a-leading-space": " " + SETTINGS_ID + "#",
    "a-leading-control": "\x01" + SETTINGS_ID + "#",
    "a-tab-inside": "https:\t" + SETTINGS_ID.removeprefix("https:") + "#",
    "a-line-feed-inside": "https:\n" + SETTINGS_ID.removeprefix("https:") + "#",
    "a-carriage-return": SETTINGS_ID + "\r#",
}
NOT_THE_ROOT = {
    "an-upper-case-scheme-without-a-hash": "HTTPS" + SETTINGS_ID.removeprefix("https"),
    "a-trailing-space": SETTINGS_ID + " #",
    "two-hashes": SETTINGS_ID + "##",
    "a-root-pointer-slash": SETTINGS_ID + "#/",
    "an-upper-case-host": SETTINGS_ID.replace("benchhand.dev", "BENCHHAND.dev") + "#",
    "a-dot-segment": SETTINGS_ID.replace("/provider/", "/provider/./") + "#",
}


@pytest.mark.parametrize("spelling", ROOT_SPELLINGS.values(), ids=ROOT_SPELLINGS.keys())
def test_root_schema_id_folds_each_spelling_the_validator_takes_for_the_root(spelling: str) -> None:
    """PR #213 review r2, P1: the validator takes a contract's ``$id`` in more than one spelling, so a table
    keyed by ``$id`` looks up ``root_schema_id``, which resolves as the validator does."""
    assert violations(spelling, {"select": ["Not_A_Name"]}) != []
    assert validation.root_schema_id(spelling) == SETTINGS_ID


@pytest.mark.parametrize("spelling", NOT_THE_ROOT.values(), ids=NOT_THE_ROOT.keys())
def test_root_schema_id_refuses_each_spelling_the_validator_refuses(spelling: str) -> None:
    with pytest.raises(UnknownSchemaError):
        violations(spelling, {})
    with pytest.raises(UnknownSchemaError):
        validation.root_schema_id(spelling)


def test_root_schema_id_of_a_part_of_a_contract_is_none() -> None:
    assert validation.root_schema_id(f"{SETTINGS_ID}#/$defs/PinnedManifest/required/0") is None
    assert validation.root_schema_id(f"{CONTRACTS}config/benchhand.schema.json#/properties/providers") is None
    assert validation.root_schema_id(f"{SETTINGS_ID}#/$defs/PinnedManifest") is None


BELOW_A_SCALAR = {
    "a-boolean": "#/$defs/PinnedManifest/additionalProperties/x",
    "an-array-item": "#/$defs/PinnedManifest/required/0/x",
    "a-character-of-a-string": "#/$defs/PinnedManifest/required/0/0",
    "a-character-through-an-encoded-slash": "#/$defs/PinnedManifest/required/0%2F0",
}


@pytest.mark.parametrize("fragment", BELOW_A_SCALAR.values(), ids=BELOW_A_SCALAR.keys())
def test_a_pointer_below_a_scalar_is_an_unknown_schema_not_a_type_error(fragment: str) -> None:
    """PR #213 round-3 review: ``referencing`` raises a TypeError below a boolean schema, which escaped the
    documented ``UnknownSchemaError`` of every function that takes a reference."""
    spelling = SETTINGS_ID + fragment
    with pytest.raises(UnknownSchemaError):
        validation.root_schema_id(spelling)
    with pytest.raises(UnknownSchemaError):
        schema_at(spelling)
    with pytest.raises(UnknownSchemaError):
        violations(spelling, {})


# A recursive YAML alias, or Python code, builds a list or mapping that holds itself. No JSON text can write one, so
# the walk that runs before the schema refuses it with the i-json rule at the container that repeats its ancestor.
COMMON_ID = f"{CONTRACTS}record/common.schema.json"  # its root accepts any JSON value


def _list_loop() -> list[Any]:
    """``[x]`` where ``x = [x]``: YAML's ``- &loop [*loop]``."""
    loop: list[Any] = []
    loop.append(loop)
    return [loop]


def _mapping_loop() -> dict[str, Any]:
    """``{"a": m}`` where ``m = {"b": m}``: YAML's ``a: &loop {b: *loop}``."""
    loop: dict[str, Any] = {}
    loop["b"] = loop
    return {"a": loop}


def _pairs_loop() -> dict[str, Any]:
    """``{"a": p}`` where ``p = [("k", p)]``: what YAML's ``a: &loop !!omap [k: *loop]`` and its ``!!pairs`` form
    both build."""
    pairs: list[Any] = []
    pairs.append(("k", pairs))
    return {"a": pairs}


def _keyed_loop(key: object) -> dict[Any, Any]:
    """A list that holds itself under a mapping key JSON can't write: YAML's ``{null: &loop [*loop]}``."""
    loop: list[Any] = []
    loop.append(loop)
    return {key: loop}


@pytest.mark.parametrize(
    ("build", "pointer"),
    [(_list_loop, "/0/0"), (_mapping_loop, "/a/b")],
    ids=["list", "mapping"],
)
def test_a_container_that_holds_itself_is_refused_not_walked_forever(
    build: Callable[[], Any], pointer: str
) -> None:
    instance = build()
    (found,) = violations(COMMON_ID, instance)
    assert (found.pointer, found.schema_path, found.message, found.quote) == (
        pointer,
        "",
        validation.I_JSON_RULE,
        None,
    )
    with pytest.raises(ContractViolation, match="i-json"):
        validate(COMMON_ID, instance)


def test_a_container_reached_twice_without_a_cycle_is_accepted() -> None:
    shared: dict[str, Any] = {"k": [1]}
    instance = {
        "a": shared,
        "b": shared,
        "c": [shared, shared],
    }  # YAML's a: &shared {k: [1]}, b: *shared, ...
    assert instance["a"] is instance["b"]
    assert violations(COMMON_ID, instance) == []
    instance["a"]["k"].append(float("nan"))  # every path to the shared node is still walked
    (found,) = violations(COMMON_ID, instance)
    assert found.pointer == "/a/k/1"


DEEP = 100_000
"""Levels of nesting, past Python's default call-stack depth."""


def test_a_deep_instance_with_a_shared_leaf_is_walked_and_a_cycle_at_its_bottom_is_refused() -> None:
    shared: dict[str, Any] = {"k": "fine"}
    root: list[Any] = []
    level = root
    for _ in range(DEEP - 1):
        inner: list[Any] = [shared]
        level.append(inner)
        level = inner
    assert violations(COMMON_ID, root) == []
    level.append(root)
    (found,) = violations(COMMON_ID, root)
    assert (found.pointer, found.message) == ("/0" + "/1" * (DEEP - 1), validation.I_JSON_RULE)


# A reader such as YAML builds containers JSON has no form for: !!omap and !!pairs give a list of tuples, which can
# alias back to the list, !!set gives a set, !!binary gives bytes, and a mapping key can be null, a number or a
# boolean. Each is refused with the i-json rule at the container, before a permissive schema could accept it or the
# walk could miss an edge through it. The cases build in Python what the YAML text gave (M5.7 slice (g)).
@pytest.mark.parametrize(
    ("build", "pointer"),
    [
        (_pairs_loop, "/a/0"),
        (lambda: {"a": {"k"}}, "/a"),
        (lambda: {"a": [1, _keyed_loop(None)]}, "/a/1"),
        (lambda: {"a": _keyed_loop(1)}, "/a"),
        (lambda: {"a": {True: "x"}}, "/a"),
        (lambda: {"a": b"a"}, "/a"),
    ],
    ids=["pairs-cycle", "set", "null-key", "integer-key", "boolean-key", "binary"],
)
def test_a_container_json_cannot_write_is_refused_at_the_container(
    build: Callable[[], Any], pointer: str
) -> None:
    instance = build()
    (found,) = violations(COMMON_ID, instance)
    assert (found.pointer, found.schema_path, found.message, found.quote) == (
        pointer,
        "",
        validation.I_JSON_RULE,
        None,
    )
    with pytest.raises(ContractViolation, match="i-json"):
        validate(COMMON_ID, instance)


def _string_fields() -> Registry:
    schema = {"type": "object", "properties": {name: {"type": "string"} for name in ("a", "b", "c")}}
    return Registry().with_resource(SYNTHETIC, Resource.from_contents(_synthetic_document(schema)))


def test_a_rejected_scalar_is_quoted_cut_to_the_quote_bound() -> None:
    long_value = 7 * 10**200  # a number's JSON text longer than the bound
    (short,) = violations(SYNTHETIC, {"a": 7}, registry=_string_fields())
    (cut,) = violations(SYNTHETIC, {"a": long_value}, registry=_string_fields())
    assert (short.pointer, short.quote) == ("/a", "7")
    expected = str(long_value)[: validation.QUOTE_MAX_CHARS - 1] + "…"
    assert (cut.pointer, cut.quote) == ("/a", expected)
    assert len(expected) == validation.QUOTE_MAX_CHARS == 120


def test_a_rejected_object_or_array_is_never_quoted_and_its_pointer_is_named() -> None:
    instance = {"a": {"k": "example-value"}, "b": ["example-value"], "c": True}
    found = violations(SYNTHETIC, instance, registry=_string_fields())
    assert {(violation.pointer, violation.quote) for violation in found} == {
        ("/a", None),
        ("/b", None),
        ("/c", "true"),
    }


def test_a_pointer_names_every_key_as_the_instance_holds_it() -> None:
    schema = {
        "type": "object",
        "additionalProperties": {"type": "object", "properties": {"n": {"type": "integer"}}},
    }
    fresh = Registry().with_resource(SYNTHETIC, Resource.from_contents(_synthetic_document(schema)))
    (found,) = violations(SYNTHETIC, {"example~key/x": {"n": "example-value"}}, registry=fresh)
    assert (found.pointer, found.quote) == ("/example~0key~1x/n", '"example-value"')


def test_a_lone_surrogate_in_a_key_is_refused_at_the_object_that_holds_it() -> None:
    (found,) = violations(f"{CONTRACTS}record/common.schema.json", {"k\ud800": 1})
    assert (found.pointer, found.message) == ("", validation.I_JSON_RULE)
    (nested,) = violations(f"{CONTRACTS}record/common.schema.json", {"a": [{"k\ud800": 1}]})
    assert nested.pointer == "/a/0"


def test_json_pointer_keeps_every_key_that_can_be_written_and_stops_before_one_that_can_not() -> None:
    assert validation.json_pointer(["café", "a~b/c", 3]) == "/café/a~0b~1c/3"
    assert validation.json_pointer(["a", "k\ud800", "b"]) == "/a"
    assert validation.json_pointer(["a", None, "b"]) == "/a"


def test_a_refused_url_is_named_by_its_pointer_and_never_quoted() -> None:
    """The shared URL type refuses userinfo, so no value of that type is quoted, a refused URL or any other."""
    url_field = f"{CONTRACTS}record/common.schema.json#/$defs/public_url"
    for rejected in ("https://user:example@host.invalid/", "example-value", 7):
        found = violations(url_field, rejected)
        assert found
        for violation in found:
            assert (violation.pointer, violation.quote) == ("", None)
            assert violation.schema_path.startswith(f"{CONTRACTS}common/url.schema.json#/$defs/https_url/")


def test_a_url_refused_by_two_schemas_is_never_quoted_by_either() -> None:
    """A STEP's ``verified.url`` fails the shared URL type and ``Common.source``'s older ``url`` pattern."""
    step = {
        "origin": "generated",
        "sha256": "0" * 64,
        "verified": {"kind": "calculation", "reference": "x", "url": "http://user:example@host.invalid/"},
    }
    found = [
        violation
        for violation in violations(f"{CONTRACTS}record/part.schema.json#/$defs/bought_step", step)
        if violation.pointer == "/verified/url"
    ]
    roots = {violation.schema_path.split("#", 1)[0] for violation in found}
    assert roots == {f"{CONTRACTS}common/url.schema.json", f"{CONTRACTS}record/common.schema.json"}
    assert {violation.quote for violation in found} == {None}
    assert not any("user:example" in violation.message and violation.quote for violation in found)


def test_only_a_built_in_scalar_is_quoted() -> None:
    class Named(str):
        pass

    assert [validation.quoted(value) for value in (object(), Named("x"), b"x", {1}, 2**70)] == [
        None,
        None,
        None,
        None,
        str(2**70),
    ]
    assert [validation.quoted(value) for value in ("é", 1.5, True, None)] == ['"é"', "1.5", "true", "null"]


def test_a_property_literally_named_properties_does_not_hide_a_property_names_error() -> None:
    schema = {"properties": {"properties": {"propertyNames": {"pattern": "^[a-z]+$"}}}}
    registry = Registry().with_resource(
        "urn:test:names",
        Resource.from_contents(
            {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:test:names", **schema}
        ),
    )
    (found,) = violations("urn:test:names", {"properties": {"Bad Name": 1}}, registry=registry)
    assert (found.pointer, found.quote) == ("/properties/Bad Name", None)


def test_json_pointer_treats_a_str_subclass_key_as_unwritable() -> None:
    class Shifty(str):
        def replace(self, old: str, new: str, /, count: SupportsIndex = -1) -> str:
            return "other"

    assert validation.json_pointer(["a", Shifty("bad"), "c"]) == "/a"


def test_a_huge_integer_is_refused_without_a_crash_and_its_quote_is_bounded() -> None:
    (found,) = violations(f"{CONTRACTS}record/common.schema.json#/$defs/record_version", 10**5000)
    assert (found.pointer, found.schema_path.rsplit("/", 1)[-1], found.quote) == ("", "const", None)
    assert validation.quoted("x" * 10**6) == '"' + "x" * (validation.QUOTE_MAX_CHARS - 2) + "…"
    assert validation.quoted(10**5000) is None


def test_a_rejected_property_name_is_refused_at_the_member_without_quoting_the_key() -> None:
    profiles = f"{CONTRACTS}record/assembly.schema.json"
    found = violations(profiles, {"profiles": {"Bad Name": {}}})
    named = [violation for violation in found if violation.schema_path.endswith("/propertyNames/pattern")]
    assert [(violation.pointer, violation.quote) for violation in named] == [("/profiles/Bad Name", None)]


def test_an_empty_key_under_property_names_is_a_violation_not_a_crash() -> None:
    found = violations(f"{CONTRACTS}project/assembly.schema.json", {"occurrence": {"": {}}})
    assert [
        (violation.pointer, violation.schema_path.rsplit("/", 1)[-1], violation.quote) for violation in found
    ] == [
        ("/occurrence/", "pattern", None),
        ("/occurrence/", "oneOf", None),
    ]


def test_a_violation_of_the_value_at_an_empty_key_points_at_the_empty_key() -> None:
    found = violations(f"{CONTRACTS}project/assembly.schema.json", {"occurrence": {"": 0, "ok": 1}})
    assert [
        (violation.pointer, violation.schema_path.rsplit("/", 1)[-1], violation.quote) for violation in found
    ] == [
        ("/occurrence/", "pattern", None),
        ("/occurrence/", "type", "0"),
        ("/occurrence/", "oneOf", "0"),
        ("/occurrence/ok", "type", "1"),
        ("/occurrence/ok", "oneOf", "1"),
    ]


def test_an_empty_key_between_two_members_of_a_path_is_kept_in_the_pointer() -> None:
    schema = {"properties": {"a": {"additionalProperties": {"additionalProperties": {"type": "integer"}}}}}
    registry = Registry().with_resource(
        "urn:test:empty",
        Resource.from_contents(
            {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:test:empty", **schema}
        ),
    )
    (found,) = violations("urn:test:empty", {"a": {"": {"b": "x"}}}, registry=registry)
    assert (found.pointer, found.quote) == ("/a//b", '"x"')


def test_two_violations_that_differ_only_in_where_an_empty_key_sits_are_both_reported() -> None:
    """PR #913 review: ``/0/x/`` and ``/0//x`` reduce to the same path without the empty keys, so the first was
    reported twice and the second never."""
    schema = {"items": {"additionalProperties": {"additionalProperties": {"type": "integer"}}}}
    registry = Registry().with_resource(
        "urn:test:siblings",
        Resource.from_contents(
            {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:test:siblings", **schema}
        ),
    )
    found = violations("urn:test:siblings", [{"x": {"": "bad"}, "": {"x": "bad"}}], registry=registry)
    assert sorted((violation.pointer, violation.quote) for violation in found) == [
        ("/0//x", '"bad"'),
        ("/0/x/", '"bad"'),
    ]


def test_a_relative_reference_resolves_against_its_own_base_through_the_string_guard() -> None:
    """PR #315 review r3: the guard looked the document up, then resolved the relative ref again from the
    document's own URI, which named a different document."""
    choice = {"type": "string"}
    registry = Registry().with_resources(
        [
            (
                "https://example.test/root.json",
                Resource.from_contents(
                    {"$schema": "https://json-schema.org/draft/2020-12/schema", "$defs": {}}
                ),
            ),
            (
                "https://example.test/nested/branch.json",
                Resource.from_contents(
                    {"$schema": "https://json-schema.org/draft/2020-12/schema", "$defs": {"Choice": choice}}
                ),
            ),
        ]
    )
    resolver = registry.resolver("https://example.test/root.json")
    assert validation._look_up(resolver, "nested/branch.json#/$defs/Choice").contents == choice


def _cycle() -> list[Any]:
    loop: list[Any] = []
    loop.append(loop)
    return loop


PLAIN = {
    "a-scalar": 3,
    "nested": {"a": [1, 2.5, "é", None, True, {"b": []}]},
    "a-shared-container": [(shared := {"k": [1]}), shared],
}
NOT_PLAIN = {
    "nan": {"a": [float("nan")]},
    "infinity": [float("inf")],
    "a-lone-surrogate": ["\ud800"],
    "a-lone-surrogate-key": {"k\ud800": 1},
    "a-cycle": _cycle(),
    "a-tuple": {"a": (1, 2)},
    "an-integer-key": {1: "x"},
    "a-null-key": {None: "x"},
    "a-set": {"a": {1}},
    "bytes": {"a": b"x"},
}


def _deeper_than_json_recurses() -> list[Any]:
    root: list[Any] = []
    level = root
    for _ in range(DEEP):
        inner: list[Any] = []
        level.append(inner)
        level = inner
    return root


WALK_FINDS_NOTHING = {
    "a-huge-integer": 10**5000,  # json won't write more digits than Python converts
    "a-nesting-json-can-not-recurse-through": _deeper_than_json_recurses(),
}


@pytest.mark.parametrize("instance", PLAIN.values(), ids=PLAIN.keys())
def test_an_instance_json_writes_and_reads_back_unchanged_has_nothing_for_the_walk_to_refuse(
    instance: Any,
) -> None:
    assert validation._survives_the_bridge(instance) is True
    assert validation._boundary_violation(COMMON_ID, instance) is None


@pytest.mark.parametrize("instance", NOT_PLAIN.values(), ids=NOT_PLAIN.keys())
def test_an_instance_json_would_change_or_refuse_is_left_to_the_walk(instance: Any) -> None:
    """The quick check never passes what the walk refuses: for each of these it says no, and the walk refuses."""
    assert validation._survives_the_bridge(instance) is False
    walked = validation._boundary_violation(COMMON_ID, instance)
    assert walked is not None
    assert walked.message in {validation.I_JSON_RULE, "NaN and Infinity are not JSON numbers"}


@pytest.mark.parametrize("instance", WALK_FINDS_NOTHING.values(), ids=WALK_FINDS_NOTHING.keys())
def test_an_instance_json_can_not_write_is_walked_and_accepted_when_it_is_json(instance: Any) -> None:
    assert validation._survives_the_bridge(instance) is False
    assert validation._boundary_violation(COMMON_ID, instance) is None


# x-dimension (spec 005, FR-053, FR-054): a quantity's unit must have the dimension its field declares.

DIMENSION_SCHEMA_ID = "https://example.test/dimension.schema.json"
DIMENSION_SCHEMA: dict[str, Any] = {
    "$id": DIMENSION_SCHEMA_ID,
    "type": "object",
    "properties": {
        "thickness": {"x-dimension": "length", "$ref": "#/$defs/quantity"},
        "load": {"x-dimension": ["force", "torque"], "$ref": "#/$defs/quantity_fact"},
        "anything": {"x-dimension": "any", "$ref": "#/$defs/quantity"},
        "badly_declared": {"x-dimension": 3},
        "any_in_a_list": {"x-dimension": ["length", "any"]},
        "unknown_name": {"x-dimension": "not_a_dimension"},
        "unknown_name_in_a_list": {"x-dimension": ["length", "not_a_dimension"]},
        "empty_list": {"x-dimension": []},
    },
    "$defs": {
        "quantity": {},
        "quantity_fact": {
            "oneOf": [
                {"properties": {"status": {"const": "known"}, "value": {"$ref": "#/$defs/quantity"}}},
                {"properties": {"status": {"const": "unknown"}}},
            ]
        },
    },
}
ENGINES = {
    "jsonschema-rs": lambda schema: ContractValidator(schema),
    "jsonschema": lambda schema: LegacyValidator(schema),
}


def _dimension_messages(engine: str, instance: Any) -> list[str]:
    return [error.message for error in ENGINES[engine](DIMENSION_SCHEMA).iter_errors(instance)]


@pytest.mark.parametrize("engine", ENGINES)
def test_x_dimension_refuses_a_listed_unit_of_another_dimension_through_a_ref(engine: str) -> None:
    assert _dimension_messages(engine, {"thickness": {"value": 2, "units": "N"}}) == [
        "unit 'N' is a force unit, and the field takes length"
    ]


@pytest.mark.parametrize("engine", ENGINES)
def test_x_dimension_refuses_the_unit_of_a_fact_that_a_oneof_holds_and_names_each_dimension(
    engine: str,
) -> None:
    instance = {"load": {"status": "known", "value": {"value": 1, "units": "mm"}}}
    assert _dimension_messages(engine, instance) == [
        "unit 'mm' is a length unit, and the field takes force or torque"
    ]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize(
    "field",
    ["badly_declared", "any_in_a_list", "unknown_name", "unknown_name_in_a_list", "empty_list"],
)
def test_x_dimension_that_is_not_any_a_dimension_name_or_a_list_of_names_refuses_every_value(
    engine: str, field: str
) -> None:
    """`any` is only the scalar; in a list, or beside an unlisted name, the keyword is malformed, and a wrong
    unit never passes it."""
    for unit in ("mm", "N"):
        assert _dimension_messages(engine, {field: {"value": 2, "units": unit}}) == [
            "x-dimension must be `any`, a dimension name, or a list of dimension names"
        ]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize(
    "instance",
    [
        {"thickness": {"value": 2, "units": "mm"}},
        {"thickness": {"lower": 1, "upper": 2, "units": "um"}},
        {"load": {"status": "known", "value": {"value": 1, "units": "N_m"}}},
        {"load": {"status": "known", "value": {"value": 1, "units": "kN"}}},
        {"load": {"status": "unknown"}},
        {"anything": {"value": 1, "units": "W"}},
        {"thickness": {"value": 2, "units": "inch"}},
        {"thickness": {"value": 2}},
        {"thickness": {"value": 2, "units": ["N"]}},
        {"thickness": 2},
    ],
    ids=[
        "length-in-mm",
        "interval-in-um",
        "torque-in-a-list",
        "force-in-a-list",
        "unknown-fact",
        "any",
        "unlisted-unit-is-left-to-the-enum",
        "no-units",
        "units-not-text",
        "bare-number",
    ],
)
def test_x_dimension_has_nothing_to_say_about_a_unit_inside_it_or_no_listed_unit(
    engine: str, instance: Any
) -> None:
    assert _dimension_messages(engine, instance) == []


RECORD_ID = f"{CONTRACTS}record/"
PART_ID = f"{RECORD_ID}part.schema.json"
CAPABILITIES_ID = f"{RECORD_ID}manufacturing-capabilities.schema.json"
QUANTITY_UNITS_ENUM = f"{CONTRACTS}common/quantity.schema.json#/$defs/units/enum"
SOURCE = {
    "kind": "datasheet",
    "reference": "Beneri DIN 471 datasheet",
    "revision": "undated, retrieved 2026-10-27",
    "url": "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
    "accessed": "2026-10-27",
}


def _known(value: Any) -> dict[str, Any]:
    return {"status": "known", "value": value, "sources": [SOURCE], "basis": "measured"}


def _record_examples(name: str) -> list[dict[str, Any]]:
    path = files("benchhand_contracts") / "examples" / "record" / f"{name}.examples.json"
    return copy.deepcopy(json.loads(path.read_text(encoding="utf-8"))["cases"][0]["valid"])


def _part_with_thickness(thickness: Any) -> dict[str, Any]:
    """A part that holds a purchased operation, whose purchase has the given thickness fact value."""
    part = _record_examples("part")[1]
    purchase = {
        "identity": _known("M3 A2 washer"),
        "specification": _known("DIN 125"),
        "ratings": _known("none"),
        "thickness": _known(thickness),
    }
    part["intent"]["route"].append({"id": "buy_washer", "kind": "purchased", "purchase": purchase})
    return part


def _capabilities_with_layer_height(quantity: Any) -> dict[str, Any]:
    record = _record_examples("manufacturing-capabilities")[0]
    record["profiles"][0]["parameters"]["layer_height"] = _known(quantity)
    return record


THICKNESS = "/intent/route/2/purchase/thickness"


def test_a_part_with_a_thickness_in_mm_is_valid() -> None:
    assert violations(PART_ID, _part_with_thickness({"value": 2, "units": "mm"})) == []


def test_a_thickness_in_newtons_is_one_dimension_violation_at_the_field() -> None:
    [violation] = violations(PART_ID, _part_with_thickness({"value": 2, "units": "N"}))
    assert violation.pointer == THICKNESS
    assert violation.schema_path == f"{PART_ID}#/$defs/purchase/properties/thickness/x-dimension"
    assert violation.message == "unit 'N' is a force unit, and the field takes length"
    with pytest.raises(ContractViolation) as caught:
        validate(PART_ID, _part_with_thickness({"value": 2, "units": "N"}))
    assert (caught.value.pointer, caught.value.message) == (violation.pointer, violation.message)


def test_a_thickness_in_inches_is_one_violation_of_the_unit_list_at_the_units() -> None:
    [violation] = violations(PART_ID, _part_with_thickness({"value": 1, "units": "inch"}))
    assert violation.pointer == f"{THICKNESS}/value/units"
    assert violation.schema_path == QUANTITY_UNITS_ENUM
    assert violation.quote == '"inch"'


def test_a_quantity_without_units_and_a_bare_number_are_each_one_violation_with_no_unit_rule() -> None:
    for thickness in ({"value": 2}, 2):
        [violation] = violations(PART_ID, _part_with_thickness(thickness))
        assert violation.pointer == THICKNESS
        assert violation.schema_path == f"{CONTRACTS}record/common.schema.json#/$defs/quantity_fact/oneOf"


def test_a_layer_height_in_newtons_breaks_the_field_dimension_and_the_field_level_units_list() -> None:
    found = violations(CAPABILITIES_ID, _capabilities_with_layer_height({"value": 0.2, "units": "N"}))
    assert [(violation.pointer, violation.schema_path.rpartition("/")[2]) for violation in found] == [
        ("/profiles/0/parameters/layer_height", "x-dimension"),
        ("/profiles/0/parameters/layer_height/value/units", "enum"),
    ]
    assert found[1].schema_path == f"{CAPABILITIES_ID}#/$defs/qty_layer_height/properties/units/enum"


def test_x_dimension_applies_in_a_schema_of_the_callers_registry_with_the_pointer_of_the_field() -> None:
    """A tool's arguments are judged against its own registry; the keyword holds there as it does for a record."""
    resource = Resource.from_contents(DIMENSION_SCHEMA, DRAFT202012)
    registry = Registry().with_resource(DIMENSION_SCHEMA_ID, resource)
    [violation] = violations(
        DIMENSION_SCHEMA_ID, {"thickness": {"value": 2, "units": "kg"}}, registry=registry
    )
    assert violation.pointer == "/thickness"
    assert violation.schema_path == f"{DIMENSION_SCHEMA_ID}#/properties/thickness/x-dimension"
    assert violation.message == "unit 'kg' is a mass unit, and the field takes length"
