# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The normaliser that splits TypeSpec's JSON Schema bundle into the published contracts (ADR-0017).

Each rewrite must accept and reject the same instances as the emitted form, so the cases validate both.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from contracts_gen.history import HistoryEntry
from contracts_gen.normalise import NormaliseError, Source, normalise
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

DIALECT = "https://json-schema.org/draft/2020-12/schema"
BASE_URI = "https://schemas.example/contracts/"
"""Not the project's own prefix: the normaliser takes the prefix it is given."""
ROOT_ID = f"{BASE_URI}demo/widget.schema.json"
LIB_ID = f"{BASE_URI}demo/library.schema.json"
CLOSED = {"not": {}}


def _decl(schema_id: str, **schema: Any) -> dict[str, Any]:
    return {"$schema": DIALECT, "$id": schema_id, **schema}


def _def(contract: str, name: str) -> str:
    return f"{BASE_URI}demo/{contract}/{name}.json"


def _bundle(*declarations: dict[str, Any]) -> dict[str, Any]:
    return {"$schema": DIALECT, "$id": "contracts.schema.json", "$defs": {d["$id"]: d for d in declarations}}


LIBRARY_ROOT = _decl(LIB_ID, anyOf=[{}])
PART_NUMBER = _decl(_def("library", "PartNumber"), type="string", pattern="^[A-Z]{3}-[0-9]{4}$")
COLOUR = _decl(_def("widget", "WidgetColour"), type="string", enum=["red", "blue"], **{"x-inline": True})
WIDGET = _decl(
    ROOT_ID,
    type="object",
    properties={
        "part": {"$ref": PART_NUMBER["$id"], "description": "the part"},
        "colour": {"$ref": COLOUR["$id"]},
        "note": {"anyOf": [{"type": "string"}, {"type": "null"}], "minLength": 1},
        "kind": {"anyOf": [{"type": "string", "const": "a"}, {"type": "string", "const": "b"}]},
        "tags": {"$ref": "#/$defs/RecordString"},
        "extra": {},
    },
    required=["part"],
    unevaluatedProperties=CLOSED,
    allOf=[{"if": {"properties": {"kind": {"const": "a"}}}, "then": {"required": ["colour"]}}],
    **{"$defs": {"RecordString": {"type": "object", "unevaluatedProperties": {"type": "string"}}}},
)
ORDER = [WIDGET["$id"], COLOUR["$id"], LIBRARY_ROOT["$id"], PART_NUMBER["$id"]]


def _source(*args: Any) -> Source:
    return Source(*args, id_prefix=BASE_URI)


def _from_json(data: dict[str, Any]) -> Source:
    return Source.from_json(data, BASE_URI)


def _published() -> dict[str, dict[str, Any]]:
    return normalise(_bundle(WIDGET, COLOUR, LIBRARY_ROOT, PART_NUMBER), _source(ORDER))


def test_the_bundle_splits_into_files_with_relative_refs() -> None:
    published = _published()
    assert set(published) == {"demo/widget.schema.json", "demo/library.schema.json"}
    widget = published["demo/widget.schema.json"]
    assert widget["$id"] == ROOT_ID
    part_ref = "library.schema.json#/$defs/PartNumber"
    assert widget["properties"]["part"] == {"description": "the part", "$ref": part_ref}
    # WidgetColour is x-inline, so it is written in place and isn't a $defs entry.
    assert widget["properties"]["colour"] == {"type": "string", "enum": ["red", "blue"]}
    assert widget["properties"]["note"] == {"minLength": 1, "type": ["string", "null"]}
    assert widget["properties"]["kind"] == {"enum": ["a", "b"]}
    assert widget["properties"]["tags"] == {"type": "object", "additionalProperties": {"type": "string"}}
    assert widget["properties"]["extra"] is True
    assert widget["additionalProperties"] is False and "unevaluatedProperties" not in widget
    assert "$defs" not in widget
    assert published["demo/library.schema.json"] == {
        "$schema": DIALECT,
        "$id": LIB_ID,
        "$defs": {"PartNumber": {"type": "string", "pattern": "^[A-Z]{3}-[0-9]{4}$"}},
    }


def _registry(schemas: Any) -> Registry:
    return Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas)


@pytest.mark.parametrize(
    "instance",
    [
        {"part": "LMP-0001"},
        {"part": "LMP-0001", "kind": "a", "colour": "red", "note": None, "tags": {"x": "y"}, "extra": [1]},
        {"part": "lmp"},
        {"part": "LMP-0001", "unknown": 1},
        {"part": "LMP-0001", "kind": "a"},
        {"part": "LMP-0001", "kind": "c"},
        {"part": "LMP-0001", "note": ""},
        {"part": "LMP-0001", "tags": {"x": 1}},
        {"part": "LMP-0001", "colour": "green"},
    ],
)
def test_the_published_form_accepts_what_the_bundle_accepts(instance: Any) -> None:
    bundle = _bundle(WIDGET, COLOUR, LIBRARY_ROOT, PART_NUMBER)
    emitted = Draft202012Validator({"$ref": ROOT_ID}, registry=_registry(bundle["$defs"].values()))
    published = Draft202012Validator({"$ref": ROOT_ID}, registry=_registry(_published().values()))
    assert published.is_valid(instance) == emitted.is_valid(instance)


def test_inlining_a_local_def_leaves_instance_data_alone() -> None:
    # A const, an example or a default that looks like a $ref to a local $defs entry is data, not a schema.
    literal = {"$ref": "#/$defs/RecordString"}
    widget = _decl(
        ROOT_ID,
        type="object",
        properties={
            "tags": {"$ref": "#/$defs/RecordString"},
            "pointer": {"const": literal, "default": literal, "examples": [literal]},
            "choice": {"enum": [literal]},
        },
        unevaluatedProperties=CLOSED,
        **{"$defs": {"RecordString": {"type": "object", "unevaluatedProperties": {"type": "string"}}}},
    )
    properties = normalise(_bundle(widget), _source([ROOT_ID]))["demo/widget.schema.json"]["properties"]
    assert properties["tags"] == {"type": "object", "additionalProperties": {"type": "string"}}
    assert properties["pointer"] == {"const": literal, "default": literal, "examples": [literal]}
    assert properties["choice"] == {"enum": [literal]}


def test_a_closed_object_beside_an_applicator_that_names_an_unlisted_property_is_refused() -> None:
    # unevaluatedProperties sees `colour` evaluated by the then branch; additionalProperties would refuse it.
    widget = _decl(
        ROOT_ID,
        type="object",
        properties={"kind": {"type": "string"}},
        unevaluatedProperties=CLOSED,
        allOf=[{"if": {"required": ["kind"]}, "then": {"properties": {"colour": {"type": "string"}}}}],
    )
    with pytest.raises(NormaliseError, match="names the property 'colour'"):
        normalise(_bundle(widget), _source([ROOT_ID]))


def test_a_contract_without_a_root_is_refused() -> None:
    with pytest.raises(NormaliseError, match="demo/library.schema.json has no root type"):
        normalise(_bundle(PART_NUMBER), _source([PART_NUMBER["$id"]]))


def test_a_declaration_the_emitter_dropped_is_reported() -> None:
    # The emitter keeps one of two declarations with the same name, even in different namespaces.
    with pytest.raises(NormaliseError, match="missing from the bundle: .*widget/Lost.json"):
        normalise(_bundle(LIBRARY_ROOT, PART_NUMBER), _source([*ORDER[2:], _def("widget", "Lost")]))


def test_a_ref_written_in_an_extension_must_resolve() -> None:
    missing = {"$ref": "library.schema.json#/$defs/Nope"}
    widget = _decl(ROOT_ID, type="object", unevaluatedProperties=CLOSED, **{"not": missing})
    with pytest.raises(NormaliseError, match="doesn't resolve"):
        normalise(_bundle(widget, LIBRARY_ROOT, PART_NUMBER), _source([ROOT_ID, *ORDER[2:]]))


def test_keywords_come_in_the_published_order_unless_a_schema_says_otherwise() -> None:
    # The emitter writes properties, required, then unevaluatedProperties; the published order puts
    # additionalProperties first, which decides the violation a {"extra": 1} instance reports.
    widget = _decl(
        ROOT_ID,
        type="object",
        properties={"name": {"type": "string", "pattern": "^/", "minLength": 2}},
        required=["name"],
        unevaluatedProperties=CLOSED,
    )
    reordered = _decl(
        ROOT_ID,
        type="object",
        properties={
            "name": {"type": "string", "pattern": "^/", "minLength": 2},
            "path": {"minLength": 2, "pattern": "^/", "x-keyword-order": ["pattern", "minLength"]},
        },
        required=["path", "name"],
        unevaluatedProperties=CLOSED,
        **{"x-required-order": ["name", "path"]},
    )
    published = normalise(_bundle(widget), _source([ROOT_ID]))["demo/widget.schema.json"]
    assert list(published) == ["$schema", "$id", "type", "additionalProperties", "required", "properties"]
    assert list(published["properties"]["name"]) == ["type", "minLength", "pattern"]
    contract_order = {"demo/widget.schema.json": ["required", "additionalProperties"]}
    published = normalise(_bundle(reordered), _source([ROOT_ID], contract_order))["demo/widget.schema.json"]
    assert list(published) == ["$schema", "$id", "type", "required", "additionalProperties", "properties"]
    assert published["required"] == ["name", "path"]
    assert list(published["properties"]["path"]) == ["pattern", "minLength"]


def test_a_required_order_must_name_the_required_properties() -> None:
    widget = _decl(ROOT_ID, type="object", required=["a", "b"], **{"x-required-order": ["a"]})
    with pytest.raises(NormaliseError, match="must reorder the required list"):
        normalise(_bundle(widget), _source([ROOT_ID]))


def test_the_source_reads_keyword_orders_and_refuses_other_namespace_extensions() -> None:
    namespace = {
        "name": "Demo.Widget",
        "baseUri": f"{BASE_URI}demo/widget/",
        "extensions": {"x-keyword-order": ["required"]},
    }
    root = {"id": ROOT_ID, "name": "Widget", "namespace": "Demo.Widget", "file": "demo/widget.tsp"}
    source = _from_json({"declarations": [root], "namespaces": [namespace]})
    assert source == _source(
        [ROOT_ID], {"demo/widget.schema.json": ["required"]}, {"demo/widget.schema.json": "Widget"}
    )
    namespace["extensions"] = {"x-version": "1.0.0"}
    with pytest.raises(NormaliseError, match="x-version would be lost"):
        _from_json({"declarations": [], "namespaces": [namespace]})
    namespace["extensions"] = {"x-keyword-order": ["nope"]}
    with pytest.raises(NormaliseError, match="must list keywords"):
        _from_json({"declarations": [], "namespaces": [namespace]})


def test_the_source_names_each_contract_root_and_refuses_a_root_without_a_name() -> None:
    defs = {"id": _def("widget", "Colour"), "name": "Colour", "file": "demo/widget.tsp"}
    root = {"id": ROOT_ID, "name": "Widget", "file": "demo/widget.tsp"}
    source = _from_json({"declarations": [root, defs], "namespaces": []})
    assert source.root_names == {"demo/widget.schema.json": "Widget"}
    with pytest.raises(NormaliseError, match="the root declaration has no TypeSpec name, None"):
        _from_json({"declarations": [{"id": ROOT_ID, "file": "demo/widget.tsp"}], "namespaces": []})


def _history_namespace(name: str, extensions: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "baseUri": f"{BASE_URI}demo/widget/", "extensions": extensions}


OWNER_ROOT = {"id": ROOT_ID, "name": "Widget", "namespace": "Owner", "file": "demo/widget.tsp"}
SIBLING_HELPER = {
    "id": _def("widget", "Helper"),
    "name": "Helper",
    "namespace": "Sibling",
    "file": "demo/sibling.tsp",
}
NEWER = [{"version": "1.1.0", "note": "Adds colour."}]


def test_namespace_history_is_taken_from_the_namespace_that_declares_the_root() -> None:
    # bhn-nmbtp, review of a1c5bb79: a second namespace with the root's @baseUri may hold defs, not its history
    owner = _history_namespace("Owner", {"x-history": NEWER})
    sibling = _history_namespace("Sibling", {})
    source = _from_json({"declarations": [OWNER_ROOT, SIBLING_HELPER], "namespaces": [owner, sibling]})
    assert source.history == {"demo/widget.schema.json": (HistoryEntry("1.1.0", "Adds colour."),)}


@pytest.mark.parametrize(
    ("extensions", "keys"),
    [({"x-history": NEWER}, "x-history"), ({"x-keyword-order": ["required"]}, "x-keyword-order")],
    ids=["history", "keyword-order"],
)
@pytest.mark.parametrize(
    "owner_history", [None, [{"version": "1.0.0", "note": "First."}]], ids=["alone", "beside"]
)
def test_a_sibling_namespace_with_the_roots_base_uri_is_refused_by_name(
    extensions: dict[str, Any], keys: str, owner_history: Any
) -> None:
    # Whichever namespace the compiler lists last, the sibling's extension neither supplies nor replaces the owner's.
    owner = _history_namespace("Owner", {} if owner_history is None else {"x-history": owner_history})
    sibling = _history_namespace("Sibling", extensions)
    for namespaces in ([owner, sibling], [sibling, owner]):
        with pytest.raises(
            NormaliseError,
            match=re.escape(
                f"namespace Sibling carries {keys} for demo/widget.schema.json, but namespace Owner declares its root"
            ),
        ):
            _from_json({"declarations": [OWNER_ROOT, SIBLING_HELPER], "namespaces": namespaces})


def test_namespace_history_for_a_root_outside_every_json_schema_namespace_is_refused() -> None:
    loose = {**OWNER_ROOT, "namespace": None}
    with pytest.raises(NormaliseError, match="no @jsonSchema namespace encloses its root"):
        _from_json(
            {"declarations": [loose], "namespaces": [_history_namespace("Sibling", {"x-history": NEWER})]}
        )


_HISTORY_COLOUR = _decl(_def("widget", "Colour"), type="string", **{"x-history": NEWER})


@pytest.mark.parametrize(
    ("declarations", "pointer"),
    [
        ([_decl(ROOT_ID, type="object", **{"x-history": NEWER})], ""),
        (
            [_decl(ROOT_ID, type="object", properties={"name": {"type": "string", "x-history": NEWER}})],
            "/properties/name",
        ),
        ([_decl(ROOT_ID, type="object"), _HISTORY_COLOUR], "/$defs/Colour"),
    ],
    ids=["root", "property", "def"],
)
def test_an_x_history_on_a_schema_instead_of_its_namespace_is_refused_not_published(
    declarations: list[dict[str, Any]], pointer: str
) -> None:
    with pytest.raises(
        NormaliseError, match=re.escape(f"demo/widget.schema.json#{pointer}: x-history belongs")
    ):
        normalise(_bundle(*declarations), _source([d["$id"] for d in declarations]))


def test_an_x_history_in_instance_data_is_data_and_is_published() -> None:
    widget = _decl(ROOT_ID, type="object", examples=[{"x-history": "a value"}])
    published = normalise(_bundle(widget), _source([ROOT_ID]))["demo/widget.schema.json"]
    assert published["examples"] == [{"x-history": "a value"}]
