# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The contracts_gen CEL targets of spec 002.

The ``canonical`` cases cover the profile digest (FR-009, FR-010; ADR-0020, "The JCS digest"): the committed JCS
vector, the refusals of a manifest outside the FR-009 subset and the depth bound of FR-048, each through both entry
points. The RFC 8785 samples themselves are the shared encoder's cases, in
``packages/benchhand-core/tests/middleware/test_digest.py``.

The ``scope`` cases cover the rule-scope file and the structural walk of each scope (FR-001, FR-003 to FR-005,
FR-014 and FR-043; SC-002), in ``contracts_gen.cel_scopes``. Their shapes are ``$defs`` entries of
``tests/fixtures/cel/scopes/shapes.schema.json``, published beside the repository's schemas as
``test/shapes.schema.json``.

The ``descriptor`` cases cover each scope's ``.proto`` files and descriptor set (FR-005, FR-006; research R4),
in ``contracts_gen.cel_proto``. They read a descriptor set back as JSON through the pinned ``buf``.

The ``profile`` cases cover each scope's environment profile manifest and cel-go env YAML (FR-006 to FR-009;
research R5), in ``contracts_gen.cel_profile``. They build a cel-expr-python environment from a generated env YAML
and descriptor set, and evaluate over activations parsed into its messages."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.finding import Finding
from benchhand_contracts.models.cel.profile_schema import BenchhandCelEnvironmentProfileManifestProvisional
from benchhand_contracts.validation import violations
from benchhand_core.cel.profile import (
    DECLARATION_SUFFIX,
    LIMIT_EXCEEDED,
    MAX_JSON_DEPTH,
    MAX_PROFILE_INTEGER,
    NOT_CANONICAL,
    SCOPE_DECLARATION_SCHEMA_ID,
    ProfileRefused,
    profile_canonical_json,
    profile_digest,
)
from benchhand_core.record.finding import Severity
from cel_expr_python import cel
from contracts_gen.cel_profile import (
    ENV_SUFFIX,
    PROFILE_SUFFIX,
    declaration_path,
    env_yaml,
    manifest_path,
    manifest_text,
    profile_manifest,
    scope_declaration,
    write_declarations,
    write_profiles,
)
from contracts_gen.cel_proto import (
    BUF_COMMAND,
    BUF_VERSION,
    CEL_EXPR_DESCRIPTOR,
    DESCRIPTOR_SET_SUFFIX,
    EMPTY_DESCRIPTOR_SET,
    PROTO_DIR,
    WRAPPERS_PROTO,
    BufVersionError,
    check_buf_version,
    write_cel_expr_descriptor,
    write_descriptor_sets,
)
from contracts_gen.cel_scopes import (
    FILE_INVALID,
    NOT_STRUCTURAL,
    PROFILE_SCHEMA_ID,
    PROTO_ROOT,
    SCOPE_FILE,
    SCOPE_FILE_NAME,
    UNKNOWN_TYPE,
    CelType,
    MessageField,
    ScopeFileRefused,
    TypedScope,
    TypedVariable,
    check_declared_types,
    load_scope_file,
    proto_json_name,
)
from contracts_gen.emit import TSP
from contracts_gen.generate import drift, generate
from contracts_gen.sources import (
    CEL_OUT,
    CONTRACTS_DIR,
    OUTPUT_DIRS,
    REPO_ROOT,
    SCHEMAS_OUT,
    Contract,
    load_contracts,
)
from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory
from pydantic import JsonValue

JCS_VECTOR = Path(__file__).parent / "fixtures" / "cel" / "jcs-vector"
MANIFEST_PATH = "benchhand_contracts/cel/flow.gate.profile.json"

_MANIFEST: dict[str, JsonValue] = {
    "manifest_version": 1,
    "name": "flow.gate",
    "container": "",
    "options": {"cross_type_numeric_comparisons": False, "homogeneous_aggregate_literals": False},
    "extensions": [{"name": "math", "version": 1}, {"name": "sets", "version": 0}],
}

_ENCODERS = pytest.mark.parametrize(
    "encode", [profile_canonical_json, profile_digest], ids=["bytes", "digest"]
)


def _vector_manifest() -> JsonValue:
    return json.loads((JCS_VECTOR / "manifest.json").read_bytes())


def test_canonical_vector_reproduced_by_the_host() -> None:
    canonical = (JCS_VECTOR / "canonical.json").read_bytes()
    digest = (JCS_VECTOR / "sha256.txt").read_text(encoding="ascii").strip()

    assert profile_canonical_json(_vector_manifest(), MANIFEST_PATH) == canonical
    assert profile_digest(_vector_manifest(), MANIFEST_PATH) == digest
    assert not canonical.endswith(b"\n"), "the canonical bytes end at the closing brace (FR-010)"


def test_canonical_vector_covers_both_integer_bounds() -> None:
    manifest = _vector_manifest()
    assert isinstance(manifest, dict)
    bounds = manifest["bounds"]
    assert isinstance(bounds, dict)
    assert {MAX_PROFILE_INTEGER, -MAX_PROFILE_INTEGER} <= set(bounds.values())


def _with(pointer: tuple[str | int, ...], value: object) -> dict[str, JsonValue]:
    manifest = copy.deepcopy(_MANIFEST)
    parent: JsonValue = manifest
    for part in pointer[:-1]:
        parent = parent[part]  # type: ignore[index]
    parent[pointer[-1]] = value  # type: ignore[index]
    return manifest


def _with_options(options: dict[object, object]) -> dict[str, JsonValue]:
    return _with(("options",), options)


class _HostileInt(int):
    """An int that reads as small to ``abs`` and as out of range to ``int``, and shows a marker when printed."""

    def __abs__(self) -> int:
        return 0

    def __int__(self) -> int:
        return 2**60

    def __repr__(self) -> str:
        return "hostile-marker"

    __str__ = __repr__


class _HostileStr(str):
    """A non-ASCII str that claims to be ASCII, and shows a marker when printed."""

    __slots__ = ()

    def isascii(self) -> bool:
        return True

    def __repr__(self) -> str:
        return "hostile-marker"

    __str__ = __repr__


class _EqualsStr(type):
    """A metaclass whose classes compare equal to ``str``, so an ``in`` test on a tuple of types would admit them."""

    def __eq__(cls, other: object) -> bool:
        return other is str or type.__eq__(cls, other)

    __hash__ = type.__hash__


class _ListPosingAsStr(list, metaclass=_EqualsStr):  # type: ignore[type-arg]
    """A list subclass whose class equals ``str``, and which the encoder still writes as a list."""


_REFUSED: dict[str, tuple[dict[str, JsonValue], str, str]] = {
    "float": (_with(("extensions", 0, "version"), 1.5), "/extensions/0/version", "1.5"),
    "integral_float": (_with(("extensions", 0, "version"), 1.0), "/extensions/0/version", "1.0"),
    "nan": (_with(("extensions", 0, "version"), math.nan), "/extensions/0/version", "nan"),
    "non_ascii_string": (_with(("container",), "na\u00efve"), "/container", "\\u00ef"),
    "lone_surrogate": (_with(("container",), "a\ud800"), "/container", "\\ud800"),
    "non_ascii_key": (_with_options({"\u00e9t\u00e9": False}), "/options/\u00e9t\u00e9", "\\u00e9"),
    "lone_surrogate_key": (_with_options({"k\udc00": False}), "/options", "\\udc00"),
    "integer_key": (_with_options({12345: False}), "/options", "12345"),
    "none_key": (_with_options({None: False}), "/options", "None"),
    "tuple_key": (_with_options({("k", 6789): False}), "/options", "6789"),
    "two_to_the_53": (_with(("extensions", 1, "version"), 2**53), "/extensions/1/version", str(2**53)),
    "minus_two_to_the_53": (
        _with(("extensions", 1, "version"), -(2**53)),
        "/extensions/1/version",
        str(2**53),
    ),
    "two_to_the_53_plus_one": (
        _with(("extensions", 1, "version"), 2**53 + 1),
        "/extensions/1/version",
        str(2**53 + 1),
    ),
    "minus_two_to_the_53_plus_one": (
        _with(("extensions", 1, "version"), -(2**53 + 1)),
        "/extensions/1/version",
        str(2**53 + 1),
    ),
    "hostile_int": (_with(("extensions", 0, "version"), _HostileInt(7)), "/extensions/0/version", "hostile"),
    "hostile_int_out_of_range": (
        _with(("extensions", 0, "version"), _HostileInt(2**60)),
        "/extensions/0/version",
        str(2**60),
    ),
    "hostile_str": (_with(("container",), _HostileStr("secret-\u00ef")), "/container", "secret"),
    "hostile_str_key": (_with_options({_HostileStr("secret-\u00ef"): False}), "/options", "secret"),
    "object_key": (_with_options({object(): False}), "/options", "object at"),
    "list_posing_as_str": (
        _with(("container",), _ListPosingAsStr(["secret-\u00ef"])),
        "/container",
        "secret",
    ),
}


def _refusal(encode: Callable[..., object], manifest: object, **bound: int) -> ProfileRefused:
    with pytest.raises(ProfileRefused) as refused:
        encode(manifest, MANIFEST_PATH, **bound)
    return refused.value


@_ENCODERS
@pytest.mark.parametrize(("manifest", "pointer", "raw"), list(_REFUSED.values()), ids=list(_REFUSED))
def test_canonical_refuses_a_manifest_outside_the_subset(
    encode: Callable[..., object], manifest: dict[str, JsonValue], pointer: str, raw: str
) -> None:
    refused = _refusal(encode, manifest)

    finding = refused.finding
    assert (finding.code, finding.severity, finding.path, finding.pointer) == (
        NOT_CANONICAL,
        Severity.error,
        MANIFEST_PATH,
        pointer,
    )
    shown = (finding.model_dump_json() + str(refused)).replace(pointer, "")  # the pointer spells a key as is
    assert shown.isascii(), "a finding never quotes the refused value"
    assert raw not in shown, "a finding never quotes the refused value"
    assert "hostile" not in shown


_NAMED = "cross_type_numeric_comparisons"
"""An options key the schema names."""


@pytest.mark.parametrize(
    ("options", "pointer", "about_a_key"),
    [
        ({_NAMED: "\u00e9", "\u00f1": False}, f"/options/{_NAMED}", False),
        ({"\u00f1": False, _NAMED: "\u00e9"}, "/options/\u00f1", True),
        ({"\u00f1": "\u00e9"}, "/options/\u00f1", True),
        ({_NAMED: False, 1: "\u00e9"}, "/options", True),
    ],
    ids=[
        "value_before_later_key",
        "key_before_later_value",
        "key_before_its_value",
        "key_after_plain_member",
    ],
)
def test_canonical_refusal_follows_document_order_through_keys(
    options: dict[object, object], pointer: str, about_a_key: bool
) -> None:
    finding = _refusal(profile_digest, _with_options(options)).finding

    assert finding.pointer == pointer
    assert ("object key" in finding.message) is about_a_key


def test_canonical_refusal_names_the_first_value_in_document_order() -> None:
    manifest = _with(("container",), "\u00e9")
    manifest["extensions"] = [{"name": "math", "version": 2**60}]

    assert _refusal(profile_digest, manifest).finding.pointer == "/container"


def test_canonical_accepts_the_integer_bounds_and_booleans() -> None:
    manifest = _with(("extensions", 0, "version"), MAX_PROFILE_INTEGER)
    manifest["bounds"] = [-MAX_PROFILE_INTEGER, True, False]

    assert b'"version":9007199254740991' in profile_canonical_json(manifest, MANIFEST_PATH)
    assert b'"bounds":[-9007199254740991,true,false]' in profile_canonical_json(manifest, MANIFEST_PATH)


def _nested_to_depth(depth: int) -> dict[str, JsonValue]:
    """The test manifest with a chain of lists under ``deep``, so that the whole manifest is ``depth`` levels deep:
    the manifest object is level 1. Built without recursion, so any depth can be made."""
    chain: JsonValue = 0
    for _ in range(depth - 1):
        chain = [chain]
    manifest = copy.deepcopy(_MANIFEST)
    manifest["deep"] = chain
    return manifest


@_ENCODERS
def test_canonical_accepts_a_manifest_at_the_depth_bound(encode: Callable[..., object]) -> None:
    assert MAX_JSON_DEPTH == 64
    encode(_nested_to_depth(MAX_JSON_DEPTH), MANIFEST_PATH)


@_ENCODERS
@pytest.mark.parametrize("depth", [MAX_JSON_DEPTH + 1, 100_000], ids=["one_past", "100k"])
def test_canonical_refuses_a_manifest_past_the_depth_bound(encode: Callable[..., object], depth: int) -> None:
    refused = _refusal(encode, _nested_to_depth(depth))

    finding = refused.finding
    assert (finding.code, finding.severity, finding.path, finding.pointer) == (
        LIMIT_EXCEEDED,
        Severity.error,
        MANIFEST_PATH,
        None,
    )
    assert "64" in finding.message
    assert "MAX_JSON_DEPTH" in finding.message


@_ENCODERS
def test_canonical_depth_bound_is_the_one_given(encode: Callable[..., object]) -> None:
    encode(_nested_to_depth(10), MANIFEST_PATH, max_json_depth=10)
    assert _refusal(encode, _nested_to_depth(11), max_json_depth=10).finding.code == LIMIT_EXCEEDED


# === the rule-scope file and the structural walk (CP-1) ======================================================

FIXTURES = Path(__file__).parent / "fixtures" / "cel" / "scopes"
CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
SHAPES_ID = f"{CONTRACTS}test/shapes.schema.json"
SHAPES = "test/shapes.schema.json"
PACKAGE = "benchhand.contracts.test.shapes"
PROFILE = {
    "extensions": [{"name": "math", "version": 2}],
    "options": {"cross_type_numeric_comparisons": False, "homogeneous_aggregate_literals": False},
    "checkers_of_record": [{"engine": "cel-expr-python", "version": "0.1.4"}],
    "container": "",
}

needs_tsp = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / CONTRACTS_DIR / TSP).is_file(),
    reason="needs Node.js and the TypeSpec compiler (pnpm --dir contracts install)",
)


@pytest.fixture(scope="module")
def contracts() -> list[Contract]:
    shapes = json.loads((FIXTURES / "shapes.schema.json").read_text(encoding="utf-8"))
    return [*load_contracts(REPO_ROOT / SCHEMAS_OUT), Contract(SHAPES, shapes)]


def _typed_scopes(path: Path, contracts: list[Contract]) -> tuple[TypedScope, ...]:
    return load_scope_file(path, contracts).scopes


def _variable(name: str, pointer: str, schema: str = SHAPES_ID) -> dict[str, str]:
    return {"name": name, "schema": schema, "pointer": pointer}


def _scope(
    *variables: dict[str, str], omit: list[dict[str, str]] | None = None, name: str = "test.scope"
) -> dict:
    return {"name": name, "slot": "dispatch", "variables": list(variables), "omit": omit or []}


def _write(tmp_path: Path, document: Any) -> Path:
    path = tmp_path / "scopes.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def _check(tmp_path: Path, contracts: list[Contract], *scopes: dict) -> tuple[TypedScope, ...]:
    return _typed_scopes(_write(tmp_path, {"profile": PROFILE, "scopes": list(scopes)}), contracts)


def _refused(tmp_path: Path, contracts: list[Contract], document: Any) -> tuple[Finding, ...]:
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(_write(tmp_path, document), contracts)
    return refused.value.findings


def _refusals(tmp_path: Path, contracts: list[Contract], *scopes: dict) -> tuple[Finding, ...]:
    return _refused(tmp_path, contracts, {"profile": PROFILE, "scopes": list(scopes)})


def _fields(scope: TypedScope, message: str) -> dict[str, CelType]:
    found = {m.full_name: m for m in scope.messages}[message]
    return {f.name: f.type for f in found.fields}


def _cel_types(cel_type: CelType) -> list[CelType]:
    return [cel_type, *(_cel_types(cel_type.element) if cel_type.element is not None else [])]


# --- FR-003 and SC-002: one refusal per non-structural shape -----------------------------------------------

NOT_STRUCTURAL_CASES = [
    ("shaped_one_of", "/properties/value", "a oneOf whose branches carry shapes is a union"),
    ("shaped_any_of", "/properties/value", "an anyOf whose branches carry shapes is a union"),
    # A union of string branches maps to string only when no branch is another JSON type or an enum.
    ("mixed_any_of", "/properties/value", "an anyOf whose branches carry shapes is a union"),
    ("string_enum_any_of", "/properties/value", "an anyOf whose branches carry shapes is a union"),
    # The branch keywords are an allow-list: an allOf beside the type or beside a $ref link, or a not whose
    # subschema holds another keyword, refuses the union.
    ("string_all_of_inline", "/properties/value", "an anyOf whose branches carry shapes is a union"),
    ("string_all_of_ref", "/properties/value", "an anyOf whose branches carry shapes is a union"),
    ("string_not_enum", "/properties/value", "an anyOf whose branches carry shapes is a union"),
    ("merging_all_of", "/properties/value", "an allOf that merges shapes"),
    ("untyped", "/properties/value", "an untyped node (true or {}) would be dyn"),
    ("unsealed", "/properties/value", "an object with properties that isn't sealed"),
    ("map_of_lists", "/properties/value", "a map of lists has no proto3 field type"),
    (
        "nullable_message",
        "/properties/value",
        "a message or null has two readings of absence (null and empty)",
    ),
    ("reserved_word", "/properties/in", "a field named with a CEL reserved word"),
    # proto3 has no field type for these either.
    ("list_of_lists", "/properties/value", "a list of lists has no proto3 field type"),
    ("list_of_maps", "/properties/value", "a list of maps has no proto3 field type"),
    ("map_of_maps", "/properties/value", "a map of maps has no proto3 field type"),
    # A null branch behind a $ref chain doesn't make a message nullable either.
    (
        "ref_nullable_message",
        "/properties/value",
        "a message or null has two readings of absence (null and empty)",
    ),
    (
        "enum_mixed",
        "/properties/value",
        "an enum or const of mixed JSON types (integer, string) has no single CEL type",
    ),
    # ProtoJSON, the activation parser, refuses a null inside a repeated or map field.
    (
        "nullable_list",
        "/properties/value",
        "a list of nullable scalars: ProtoJSON can't read a null item in it",
    ),
    (
        "nullable_map",
        "/properties/value",
        "a map of nullable scalars: ProtoJSON can't read a null value in it",
    ),
]


@pytest.mark.parametrize(
    ("case", "below", "reason"), NOT_STRUCTURAL_CASES, ids=[c[0] for c in NOT_STRUCTURAL_CASES]
)
def test_scope_refuses_each_non_structural_shape_once_naming_path_and_reason(
    tmp_path: Path, contracts: list[Contract], case: str, below: str, reason: str
) -> None:
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", f"/$defs/{case}")))
    assert [(f.code, f.path, f.pointer, f.message) for f in findings] == [
        (NOT_STRUCTURAL, SCOPE_FILE, "/scopes/0/variables/0", f"{SHAPES}#/$defs/{case}{below}: {reason}")
    ]


def test_scope_refuses_a_name_collision_between_two_nodes(tmp_path: Path, contracts: list[Contract]) -> None:
    """foo_bar and fooBar both give the message CollisionHolderFooBar (the module's naming rule)."""
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", "/$defs/collision_holder")))
    message = f"{PACKAGE}.CollisionHolderFooBar"
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (
            NOT_STRUCTURAL,
            "/scopes/0",
            f"{SHAPES}#/$defs/collision_holder/properties/fooBar: it and "
            f"{SHAPES}#/$defs/collision_holder/properties/foo_bar both type as the message {message}",
        )
    ]


def test_scope_walk_past_its_depth_bound_is_refused(tmp_path: Path, contracts: list[Contract]) -> None:
    """A $ref cycle with no message to stop at: the walk's own bound."""
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", "/$defs/endless")))
    assert [f.code for f in findings] == [LIMIT_EXCEEDED]


def _deep_chain(levels: int) -> dict[str, Any]:
    """A string whose anyOf ends in a chain of ``levels`` nested inline allOf clauses, with no $ref."""
    chain: dict[str, Any] = {"maxLength": 9}
    for _ in range(levels):
        chain = {"allOf": [chain]}
    return {"type": "string", "anyOf": [{"minLength": 1}, chain]}


@pytest.mark.parametrize(("levels", "codes"), [(10, []), (70, [LIMIT_EXCEEDED])], ids=["shallow", "deep"])
def test_scope_search_for_a_shape_in_nested_combinators_is_bounded(
    tmp_path: Path, contracts: list[Contract], levels: int, codes: list[str]
) -> None:
    deep = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{CONTRACTS}test/deep.schema.json",
    }
    extra = [*contracts, Contract("test/deep.schema.json", {**deep, **_deep_chain(levels)})]
    document = {
        "profile": PROFILE,
        "scopes": [_scope(_variable("v", "", f"{CONTRACTS}test/deep.schema.json"))],
    }
    path = _write(tmp_path, document)
    if not codes:
        (scope,) = _typed_scopes(path, extra)
        assert [v.type.cel_name for v in scope.variables] == ["string"]
        return
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(path, extra)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        (LIMIT_EXCEEDED, "test/deep.schema.json#: the search for a shape passes 64 nested combinators")
    ]


def test_scope_reports_one_finding_per_node_when_two_variables_reach_it(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    bad = "/$defs/shaped_one_of/properties/value"
    findings = _refusals(tmp_path, contracts, _scope(_variable("a", bad), _variable("b", bad)))
    assert [(f.code, f.pointer) for f in findings] == [(NOT_STRUCTURAL, "/scopes/0/variables/0")]


def test_scope_reports_a_name_collision_once_when_two_variables_reach_it(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    holder = "/$defs/collision_holder"
    findings = _refusals(tmp_path, contracts, _scope(_variable("a", holder), _variable("b", holder)))
    assert [(f.code, f.pointer) for f in findings] == [(NOT_STRUCTURAL, "/scopes/0")]


def test_scope_keeps_the_first_refusal_of_a_node_that_also_collides(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    """fooBar is a nullable object: its message is named before nullability refuses it, and the collision
    pass then meets it again. One finding, the first."""
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", "/$defs/collision_nullable")))
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (
            NOT_STRUCTURAL,
            "/scopes/0/variables/0",
            f"{SHAPES}#/$defs/collision_nullable/properties/fooBar: "
            "a message or null has two readings of absence (null and empty)",
        )
    ]


def _hops_contract(hops: int, null_links: int) -> Contract:
    """A sealed root whose value reaches, through ``hops`` $refs, a union of a string and a null branch behind
    ``null_links`` more $refs."""
    defs: dict[str, Any] = {f"hop{n}": {"$ref": f"#/$defs/hop{n + 1}"} for n in range(hops)}
    defs[f"hop{hops}"] = {"oneOf": [{"type": "string"}, {"$ref": "#/$defs/null0"}]}
    defs |= {f"null{n}": {"$ref": f"#/$defs/null{n + 1}"} for n in range(null_links - 1)}
    defs[f"null{null_links - 1}"] = {"type": "null"}
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{CONTRACTS}test/hops.schema.json",
        "type": "object",
        "additionalProperties": False,
        "properties": {"value": {"$ref": "#/$defs/hop0"}},
        "$defs": defs,
    }
    return Contract("test/hops.schema.json", schema)


@pytest.mark.parametrize(("hops", "refused"), [(0, False), (60, True)], ids=["shallow-union", "deep-union"])
def test_scope_null_branch_search_spends_the_walk_budget(
    tmp_path: Path, contracts: list[Contract], hops: int, refused: bool
) -> None:
    """Ten links to the null branch fit the budget at the top, and not after 60 $refs of walking."""
    extra = [*contracts, _hops_contract(hops, 10)]
    document = {
        "profile": PROFILE,
        "scopes": [_scope(_variable("v", "", f"{CONTRACTS}test/hops.schema.json"))],
    }
    path = _write(tmp_path, document)
    if not refused:
        (scope,) = _typed_scopes(path, extra)
        assert _fields(scope, "benchhand.contracts.test.hops.Hops")["value"].cel_name == "wrapper(string)"
        return
    with pytest.raises(ScopeFileRefused) as refusal:
        _typed_scopes(path, extra)
    assert [f.code for f in refusal.value.findings] == [LIMIT_EXCEEDED]


def test_scope_types_a_recursive_message_once(tmp_path: Path, contracts: list[Contract]) -> None:
    (scope,) = _check(tmp_path, contracts, _scope(_variable("v", "/$defs/tree")))
    assert _fields(scope, f"{PACKAGE}.Tree")["children"].cel_name == f"list({PACKAGE}.Tree)"


# --- ADR-0020, amended 2026-12-01: a union of string branches is a string ------------------------------------


def test_scope_types_a_union_of_string_branches_as_string(tmp_path: Path, contracts: list[Contract]) -> None:
    """The branches differ by format, pattern, length and not, inline or behind a $ref chain, in an anyOf or
    a oneOf. The union stays a string as a list's item and beside null."""
    (scope,) = _check(tmp_path, contracts, _scope(_variable("v", "/$defs/string_any_of")))
    assert {name: t.cel_name for name, t in _fields(scope, f"{PACKAGE}.StringAnyOf").items()} == {
        "value": "string",
        "items": "list(string)",
        "maybe": "wrapper(string)",
    }
    assert scope.message_names() == {f"{PACKAGE}.StringAnyOf"}


PRODUCT_ID = f"{CONTRACTS}record/product.schema.json"
FINDINGS_ID = f"{CONTRACTS}record/manufacturing-findings.schema.json"
PRODUCT = "benchhand.contracts.record.product"
FINDINGS = "benchhand.contracts.record.manufacturing_findings"
STRING_UNION_SCOPE = _scope(
    _variable("basis", "/$defs/basis_item", PRODUCT_ID),
    _variable("invalidation", "/$defs/invalidation", PRODUCT_ID),
    _variable("producer", "/$defs/disposition/properties/producer", FINDINGS_ID),
)
"""Variables over the published schemas' string unions: record/product's basis_item_name, as one field and as a
list's item, and record/manufacturing-findings' producer.bundle. producer is a $ref to producer_bundle (1.2.0),
so its message is named for that definition."""


def test_scope_types_the_published_string_unions_as_string(tmp_path: Path) -> None:
    (scope,) = _check(tmp_path, load_contracts(REPO_ROOT / SCHEMAS_OUT), STRING_UNION_SCOPE)
    assert _fields(scope, f"{PRODUCT}.BasisItem")["item"].cel_name == "string"
    assert _fields(scope, f"{PRODUCT}.Invalidation")["changed"].cel_name == "list(string)"
    assert _fields(scope, f"{FINDINGS}.ProducerBundle")["bundle"].cel_name == "string"


# --- FR-004: validation-only keywords --------------------------------------------------------------------

IGNORED_CASES = [
    ("pattern", {"value": "string"}),
    ("bounds", {"value": "int", "text": "string", "items": "list(double)"}),
    ("if_then_else", {"value": "string", "other": "string"}),
    ("not", {"value": "string"}),
    ("one_of_required", {"value": "string", "other": "string"}),
    ("scalar_or_null", {"value": "wrapper(string)", "other": "wrapper(int)"}),
    # The null branch through a two-link $ref chain still gives a wrapper.
    ("ref_nullable_scalar", {"value": "wrapper(string)"}),
    # An enum or const without type: an integral number is int, any other number double.
    ("const_float", {"value": "int"}),
    ("enum_numbers", {"value": "double"}),
]


@pytest.mark.parametrize(("case", "types"), IGNORED_CASES, ids=[c[0] for c in IGNORED_CASES])
def test_scope_ignores_validation_only_keywords(
    tmp_path: Path, contracts: list[Contract], case: str, types: dict[str, str]
) -> None:
    (scope,) = _check(tmp_path, contracts, _scope(_variable("v", f"/$defs/{case}")))
    message = f"{PACKAGE}.{''.join(part.capitalize() for part in case.split('_'))}"
    assert {name: t.cel_name for name, t in _fields(scope, message).items()} == types


# --- FR-005: ADR-0020's mapping table, one case per row ----------------------------------------------------

TYPE_TABLE = [
    ("required string", "req_string", "string", True),
    ("required integer", "req_integer", "int", True),
    ("required number", "req_number", "double", True),
    ("required boolean", "req_boolean", "bool", True),
    ("optional scalar", "opt_string", "string", False),
    ("nullable scalar", "nullable_string", "wrapper(string)", False),
    ("sealed object", "sealed", f"{PACKAGE}.Leaf", False),
    ("additionalProperties schema", "map", "map(string, int)", False),
    ("array", "array", "list(string)", False),
    ("enum of strings", "enum", "string", False),
]


@pytest.mark.parametrize("row", TYPE_TABLE, ids=[c[0] for c in TYPE_TABLE])
def test_type_table(tmp_path: Path, contracts: list[Contract], row: tuple[str, str, str, bool]) -> None:
    label, name, cel, required = row
    (scope,) = _check(tmp_path, contracts, _scope(_variable("v", "/$defs/table")))
    (table,) = [m for m in scope.messages if m.full_name == f"{PACKAGE}.Table"]
    (found,) = [f for f in table.fields if f.name == name]
    assert (found.type.cel_name, found.required) == (cel, required), label


# --- FR-043: the file and its contract ---------------------------------------------------------------------


def test_scope_file_invalid_is_refused_before_any_scope_is_walked(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    """The file lacks profile, and its one scope isn't structural: only the contract failure is reported."""
    findings = _refused(tmp_path, contracts, {"scopes": [_scope(_variable("v", "/$defs/shaped_one_of"))]})
    assert [(f.code, f.path, f.pointer, f.message) for f in findings] == [
        (FILE_INVALID, SCOPE_FILE, "", "the scope file lacks the required property profile")
    ]


def test_scope_file_finding_never_quotes_a_value(tmp_path: Path, contracts: list[Contract]) -> None:
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", "/$defs/leaf"), name="Quoted Zq9 value"))
    assert [(f.code, f.pointer) for f in findings] == [(FILE_INVALID, "/scopes/0/name")]
    assert all("Zq9" not in f.model_dump_json() for f in findings)


def test_scope_file_refuses_two_scopes_of_one_name(tmp_path: Path, contracts: list[Contract]) -> None:
    leaf = _variable("v", "/$defs/leaf")
    findings = _refusals(tmp_path, contracts, _scope(leaf), _scope(leaf), _scope(leaf, name="test.other"))
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (
            FILE_INVALID,
            "/scopes/1/name",
            "this scope repeats the name of /scopes/0; each scope name appears once",
        )
    ]


def test_scope_file_refuses_two_variables_of_one_name(tmp_path: Path, contracts: list[Contract]) -> None:
    findings = _refusals(
        tmp_path, contracts, _scope(_variable("v", "/$defs/leaf"), _variable("v", "/$defs/table"))
    )
    assert [(f.code, f.pointer) for f in findings] == [(FILE_INVALID, "/scopes/0/variables/1/name")]


def test_scope_file_that_isnt_yaml_is_refused(tmp_path: Path, contracts: list[Contract]) -> None:
    path = tmp_path / "scopes.yaml"
    path.write_text("profile: [unclosed\n", encoding="utf-8")
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(path, contracts)
    (finding,) = refused.value.findings
    assert (finding.code, finding.line) == (FILE_INVALID, 2)


def _raw_scope_file(tmp_path: Path, profile_container: str, scope_name: str) -> Path:
    document = {
        "profile": {**PROFILE, "container": "CONTAINER"},
        "scopes": [_scope(_variable("v", "/$defs/leaf"))],
    }
    text = yaml.safe_dump(document, sort_keys=False)
    text = text.replace("container: CONTAINER", f"container: {profile_container}")
    text = text.replace("name: test.scope", f"name: {scope_name}")
    path = tmp_path / "scopes.yaml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "case",
    [
        (
            "2026-02-31",
            "test.scope",
            "/profile/container",
            "this value breaks the `pattern` rule of Cel.Scope.RuleScopeFile",
        ),
        (
            '""',
            '"\\ud800"',
            "/scopes/0/name",
            "this value holds a value that isn't I-JSON (RFC 7493), such as a lone surrogate or a cycle",
        ),
        (
            ".nan",
            "test.scope",
            "/profile/container",
            "this value holds NaN or Infinity, which isn't a JSON number",
        ),
    ],
    ids=["unquoted-impossible-date", "escaped-lone-surrogate", "nan"],
)
def test_scope_file_values_yaml_builds_badly_are_refused_by_the_shared_validator(
    tmp_path: Path, contracts: list[Contract], case: tuple[str, str, str, str]
) -> None:
    container, name, pointer, message = case
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(_raw_scope_file(tmp_path, container, name), contracts)
    assert [(f.code, f.pointer, f.message) for f in refused.value.findings] == [
        (FILE_INVALID, pointer, message)
    ]


@pytest.mark.parametrize(
    ("container", "message"),
    [
        ("!!timestamp 2026-02-31", "the scope file can't be parsed as YAML"),
        ("!!binary aGVsbG8=", "the scope file holds a YAML value that JSON data can't hold"),
        ("&loop [*loop]", "the scope file holds a YAML value that JSON data can't hold"),
    ],
    ids=["explicit-impossible-date", "binary", "recursive-alias"],
)
def test_scope_file_parser_failure_is_refused_without_its_text(
    tmp_path: Path, contracts: list[Contract], container: str, message: str
) -> None:
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(_raw_scope_file(tmp_path, container, "test.scope"), contracts)
    assert [(f.code, f.pointer, f.message) for f in refused.value.findings] == [(FILE_INVALID, "", message)]


def test_scope_file_with_a_raw_nul_is_refused_without_the_reader_error(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    """PyYAML's reader refuses a NUL as the loader is built, before any parsing."""
    path = tmp_path / "scopes.yaml"
    path.write_text("profile:\x00\n", encoding="utf-8")
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(path, contracts)
    assert [(f.code, f.pointer, f.message) for f in refused.value.findings] == [
        (FILE_INVALID, "", "the scope file can't be parsed as YAML")
    ]
    assert "\\x00" not in str(refused.value) and "\x00" not in str(refused.value)


def test_scope_file_that_is_missing_is_refused(tmp_path: Path, contracts: list[Contract]) -> None:
    with pytest.raises(ScopeFileRefused) as refused:
        _typed_scopes(tmp_path / "absent.yaml", contracts)
    assert [f.code for f in refused.value.findings] == [FILE_INVALID]


def test_scope_dangling_pointer_and_unknown_schema_are_refused(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    findings = _refusals(
        tmp_path,
        contracts,
        _scope(_variable("a", "/$defs/absent"), _variable("b", "", f"{CONTRACTS}record/absent.schema.json")),
    )
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (FILE_INVALID, "/scopes/0/variables/0/pointer", f"resolves to no schema in {SHAPES}"),
        (FILE_INVALID, "/scopes/0/variables/1/schema", "names no published schema"),
    ]


@pytest.mark.parametrize(
    ("schema", "pointer", "rel_path"),
    [
        (SHAPES_ID, "/$defs/with_examples/examples/0", SHAPES),
        (f"{CONTRACTS}record/common.schema.json", "/examples/\u00b2", "record/common.schema.json"),
        (SHAPES_ID, "/$defs/shaped_one_of/properties/value/oneOf/\u00b2", SHAPES),
        (SHAPES_ID, "/$defs/shaped_one_of/properties/value/oneOf/01", SHAPES),
        (SHAPES_ID, "/$defs/shaped_one_of/properties/value/oneOf/2", SHAPES),
        (SHAPES_ID, "/$defs/shaped_one_of/properties/value/oneOf/" + "1" * 4301, SHAPES),
        (SHAPES_ID, "/$defs/leaf/required/0", SHAPES),
    ],
    ids=[
        "into-examples",
        "superscript-index-in-examples",
        "superscript-index",
        "leading-zero",
        "past-the-end",
        "4301-digit-index",
        "into-required",
    ],
)
def test_scope_pointer_steps_only_through_schema_positions(
    tmp_path: Path, contracts: list[Contract], schema: str, pointer: str, rel_path: str
) -> None:
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", pointer, schema)))
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (FILE_INVALID, "/scopes/0/variables/0/pointer", f"resolves to no schema in {rel_path}")
    ]


def test_scope_pointer_takes_an_rfc_6901_array_index(tmp_path: Path, contracts: list[Contract]) -> None:
    (scope,) = _check(
        tmp_path, contracts, _scope(_variable("v", "/$defs/shaped_one_of/properties/value/oneOf/1"))
    )
    assert [v.type.cel_name for v in scope.variables] == ["int"]


@pytest.mark.parametrize(
    ("entry", "pointer", "message"),
    [
        ({"variable": "v", "path": "absent"}, "/scopes/0/omit/0/path", "names no field below its variable"),
        (
            {"variable": "v", "path": "req_string.inner"},
            "/scopes/0/omit/0/path",
            "names no field below its variable",
        ),
        (
            {"variable": "w", "path": "req_string"},
            "/scopes/0/omit/0/variable",
            "names no variable of the scope",
        ),
    ],
    ids=["no-such-field", "below-a-scalar", "no-such-variable"],
)
def test_scope_unknown_omitted_path_is_refused(
    tmp_path: Path, contracts: list[Contract], entry: dict[str, str], pointer: str, message: str
) -> None:
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", "/$defs/table"), omit=[entry]))
    assert [(f.code, f.pointer, f.message) for f in findings] == [(FILE_INVALID, pointer, message)]


# --- FR-001: variables and omitted fields --------------------------------------------------------------------


def test_scope_two_variables_over_separate_schemas_with_an_omitted_required_field(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    """Critique C3: evidence is required in record/verification-row, and the scope leaves it out."""
    (scope,) = _check(
        tmp_path,
        contracts,
        _scope(
            _variable("row", "", f"{CONTRACTS}record/verification-row.schema.json"),
            _variable("bom", "", f"{CONTRACTS}record/bom-row.schema.json"),
            omit=[{"variable": "row", "path": "evidence"}],
        ),
    )
    assert [(v.name, v.type.cel_name) for v in scope.variables] == [
        ("row", "benchhand.contracts.record.verification_row.VerificationRow"),
        ("bom", "benchhand.contracts.record.bom_row.BomRow"),
    ]
    row = _fields(scope, "benchhand.contracts.record.verification_row.VerificationRow")
    assert "evidence" not in row
    assert {"requirement", "method", "criteria", "result"} <= row.keys()
    assert {"PN", "qty", "mass"} <= _fields(scope, "benchhand.contracts.record.bom_row.BomRow").keys()


def test_scope_omission_removes_the_field_for_every_variable_reaching_its_node(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    """The stated limit: omitting table.sealed.m also leaves m out of Leaf as the variable leaf reads it."""
    (scope,) = _check(
        tmp_path,
        contracts,
        _scope(
            _variable("table", "/$defs/table"),
            _variable("leaf", "/$defs/leaf"),
            omit=[{"variable": "table", "path": "sealed.m"}],
        ),
    )
    assert [v.type.cel_name for v in scope.variables] == [f"{PACKAGE}.Table", f"{PACKAGE}.Leaf"]
    assert list(_fields(scope, f"{PACKAGE}.Leaf")) == ["n"]


def test_scope_omission_leaves_out_a_non_structural_field(tmp_path: Path, contracts: list[Contract]) -> None:
    (scope,) = _check(
        tmp_path,
        contracts,
        _scope(_variable("v", "/$defs/shaped_one_of"), omit=[{"variable": "v", "path": "value"}]),
    )
    assert _fields(scope, f"{PACKAGE}.ShapedOneOf") == {}


# --- declared types (the profile's MessageTypeName) ----------------------------------------------------------


def test_scope_variable_that_types_as_a_list_is_refused_as_an_unknown_type(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    findings = _refusals(tmp_path, contracts, _scope(_variable("names", "/$defs/table/properties/array")))
    assert [(f.code, f.path, f.pointer, f.message) for f in findings] == [
        (
            UNKNOWN_TYPE,
            SCOPE_FILE,
            "/scopes/0/variables/0/pointer",
            "variable names: its type is neither a CEL primitive nor a message of the test.scope descriptor set",
        )
    ]


def test_scope_declared_type_must_name_a_message_of_the_scope(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    (scope,) = _check(tmp_path, contracts, _scope(_variable("v", "/$defs/leaf")))
    declared = [
        {"name": "v", "type": f"{PACKAGE}.Leaf"},
        {"name": "n", "type": "int"},
        {"name": "w", "type": f"{PACKAGE}.Table"},
        {"name": "in", "type": "not a type!"},
    ]
    findings = check_declared_types(scope, declared, contracts, "manifest.json")
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (
            UNKNOWN_TYPE,
            "/variables/2/type",
            f"variable w: type {PACKAGE}.Table is neither a CEL primitive nor a message of the test.scope "
            "descriptor set",
        ),
        (
            UNKNOWN_TYPE,
            "/variables/3/type",
            "the variable at /variables/3: its type is neither a CEL primitive nor a message of the test.scope "
            "descriptor set",
        ),
    ]


# --- the shipped scope file and the generator -----------------------------------------------------------------


def test_scope_shipped_file_is_structural_and_types_nothing_dyn() -> None:
    """FR-003: no field of any message the shipped scopes reach, and no variable, is typed dyn."""
    scopes = _typed_scopes(
        REPO_ROOT / CONTRACTS_DIR / SCOPE_FILE_NAME, load_contracts(REPO_ROOT / SCHEMAS_OUT)
    )
    assert scopes
    types = [t for s in scopes for v in s.variables for t in _cel_types(v.type)]
    types += [t for s in scopes for m in s.messages for f in m.fields for t in _cel_types(f.type)]
    scalars = {t.name for t in types if t.kind == "scalar"}
    assert scalars <= {"string", "int", "double", "bool"}
    messages = {m.full_name for s in scopes for m in s.messages}
    assert {t.name for t in types if t.kind == "message"} <= messages
    assert all("dyn" not in t.cel_name for t in types)


@needs_tsp
def test_scope_file_refusal_stops_generate_and_drift(tmp_path: Path) -> None:
    contracts_dir = tmp_path / CONTRACTS_DIR
    source = REPO_ROOT / CONTRACTS_DIR
    shutil.copytree(source, contracts_dir, ignore=shutil.ignore_patterns("node_modules", "tsp-output"))
    (contracts_dir / "node_modules").symlink_to(source / "node_modules")
    scope_file = contracts_dir / SCOPE_FILE_NAME
    scope_file.write_text(
        scope_file.read_text().replace(
            "pointer: /$defs/GateActivation/properties/gate\n", "pointer: /$defs/absent\n"
        )
    )
    tree = tmp_path / "tree"
    with pytest.raises(ScopeFileRefused) as refused:
        generate(tree, contracts_dir)
    assert [f.code for f in refused.value.findings] == [FILE_INVALID]
    assert not tree.exists()
    with pytest.raises(ScopeFileRefused):
        drift(tree, contracts_dir)


# === each scope's .proto files and descriptor set (CP-3) ====================================================

IN_CI = os.environ.get("CI") == "true"
needs_buf = pytest.mark.skipif(
    shutil.which(BUF_COMMAND) is None and not IN_CI,
    reason=f"buf is not on PATH: run `mise install` to get buf {BUF_VERSION}, as mise.toml pins it",
)
"""Skip a descriptor-set test locally when buf is missing; in CI it runs, and fails without it."""

_WRAPPER_TYPES = {
    ".google.protobuf.StringValue": "string",
    ".google.protobuf.Int64Value": "int",
    ".google.protobuf.DoubleValue": "double",
    ".google.protobuf.BoolValue": "bool",
}
_PROTO_SCALARS = {"TYPE_STRING": "string", "TYPE_INT64": "int", "TYPE_DOUBLE": "double", "TYPE_BOOL": "bool"}


def _descriptor_messages(descriptor_set: Path) -> dict[str, dict[str, Any]]:
    """The messages of a descriptor set by full name, read back as JSON by buf, without the imported
    well-known types."""
    output = subprocess.run(
        [BUF_COMMAND, "build", str(descriptor_set), "-o", "-#format=json"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    return {
        f"{file['package']}.{message['name']}": message
        for file in json.loads(output)["file"]
        if not file["package"].startswith("google.")
        for message in file.get("messageType", [])
    }


def _reading(field: dict[str, Any], message: dict[str, Any]) -> str:
    """The CEL type a descriptor field reads as, by ADR-0020's table read backwards."""
    type_name = field.get("typeName", "")
    if field["label"] == "LABEL_REPEATED":
        entries = {nested["name"]: nested for nested in message.get("nestedType", [])}
        entry = entries.get(type_name.rpartition(".")[2])
        if entry is not None and entry.get("options", {}).get("mapEntry"):
            key, value = entry["field"]
            assert key["type"] == "TYPE_STRING"
            return f"map(string, {_reading(value, entry)})"
        return f"list({_reading({**field, 'label': 'LABEL_OPTIONAL'}, message)})"
    if field["type"] == "TYPE_MESSAGE":
        wrapped = _WRAPPER_TYPES.get(type_name)
        return f"wrapper({wrapped})" if wrapped else type_name.removeprefix(".")
    return _PROTO_SCALARS[field["type"]]


def _proto_fields(message: dict[str, Any]) -> dict[str, tuple[str, bool]]:
    return {
        field["name"]: (_reading(field, message), field.get("proto3Optional", False))
        for field in message.get("field", [])
    }


def _expected_fields(fields: tuple[MessageField, ...]) -> dict[str, tuple[str, bool]]:
    """ADR-0020: an optional scalar that isn't nullable and an optional message are proto3 ``optional`` fields."""
    return {
        field.name: (
            field.type.cel_name,
            field.type.kind in ("scalar", "message") and not field.type.nullable and not field.required,
        )
        for field in fields
    }


@needs_buf
def test_descriptor_set_types_each_field_by_the_adr_0020_table(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    scopes = _check(tmp_path, contracts, _scope(_variable("t", "/$defs/table")))
    out = tmp_path / "cel"
    write_descriptor_sets(scopes, out)
    messages = _descriptor_messages(out / f"test.scope{DESCRIPTOR_SET_SUFFIX}")
    assert sorted(messages) == [f"{PACKAGE}.Leaf", f"{PACKAGE}.Table"]
    assert _proto_fields(messages[f"{PACKAGE}.Table"]) == {
        "req_string": ("string", False),
        "req_integer": ("int", False),
        "req_number": ("double", False),
        "req_boolean": ("bool", False),
        "opt_string": ("string", True),
        "nullable_string": ("wrapper(string)", False),
        "sealed": (f"{PACKAGE}.Leaf", True),
        "map": ("map(string, int)", False),
        "array": ("list(string)", False),
        "enum": ("string", True),
    }
    assert [f["number"] for f in messages[f"{PACKAGE}.Table"]["field"]] == list(range(1, 11))


@needs_buf
def test_the_vendored_cel_expr_protos_build_the_committed_descriptor_set_of_the_checked_expression(
    tmp_path: Path,
) -> None:
    write_cel_expr_descriptor(tmp_path)

    built = tmp_path / "cel-expr.binpb"
    assert built.read_bytes() == (REPO_ROOT / CEL_OUT / "cel-expr.binpb").read_bytes(), "run just contracts"
    names = {
        message.name
        for file in descriptor_pb2.FileDescriptorSet.FromString(built.read_bytes()).file
        for message in file.message_type
    }
    assert {"CheckedExpr", "Expr", "SourceInfo", "Type"} <= names


@needs_buf
def test_descriptor_set_declares_a_union_of_string_branches_as_a_plain_string(tmp_path: Path) -> None:
    """basis_item_name and producer.bundle are required, so each is a plain proto3 string, not optional and
    not a wrapper; invalidation.changed is a repeated string."""
    scopes = _check(tmp_path, load_contracts(REPO_ROOT / SCHEMAS_OUT), STRING_UNION_SCOPE)
    out = tmp_path / "cel"
    write_descriptor_sets(scopes, out)
    messages = _descriptor_messages(out / f"test.scope{DESCRIPTOR_SET_SUFFIX}")
    assert _proto_fields(messages[f"{PRODUCT}.BasisItem"])["item"] == ("string", False)
    assert _proto_fields(messages[f"{PRODUCT}.Invalidation"])["changed"] == ("list(string)", False)
    assert _proto_fields(messages[f"{FINDINGS}.ProducerBundle"])["bundle"] == ("string", False)


@needs_buf
def test_descriptor_set_of_each_shipped_scope_holds_one_message_per_node_it_reaches(tmp_path: Path) -> None:
    scopes = _typed_scopes(
        REPO_ROOT / CONTRACTS_DIR / SCOPE_FILE_NAME, load_contracts(REPO_ROOT / SCHEMAS_OUT)
    )
    write_descriptor_sets(scopes, tmp_path)
    for scope in scopes:
        descriptor_set = tmp_path / f"{scope.name}{DESCRIPTOR_SET_SUFFIX}"
        messages = _descriptor_messages(descriptor_set)
        assert set(messages) == scope.message_names(), scope.name
        for message in scope.messages:
            fields = _proto_fields(messages[message.full_name])
            assert fields == _expected_fields(message.fields), message.full_name
        committed = REPO_ROOT / CEL_OUT / descriptor_set.name
        assert committed.read_bytes() == descriptor_set.read_bytes(), (
            f"{committed} is stale: run just contracts"
        )


@needs_buf
def test_descriptor_two_scopes_omitting_different_fields_of_one_node_write_two_projections(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    scopes = _check(
        tmp_path,
        contracts,
        _scope(_variable("leaf", "/$defs/leaf"), omit=[{"variable": "leaf", "path": "m"}], name="test.no_m"),
        _scope(_variable("leaf", "/$defs/leaf"), omit=[{"variable": "leaf", "path": "n"}], name="test.no_n"),
    )
    out = tmp_path / "cel"
    write_descriptor_sets(scopes, out)
    proto = "benchhand/contracts/test/shapes.proto"
    assert sorted(p.relative_to(out).as_posix() for p in (out / PROTO_DIR).rglob("*.proto")) == [
        f"{PROTO_DIR}/test.no_m/{proto}",
        f"{PROTO_DIR}/test.no_n/{proto}",
    ]
    assert " m = " not in (out / PROTO_DIR / "test.no_m" / proto).read_text()
    assert " n = " not in (out / PROTO_DIR / "test.no_n" / proto).read_text()
    no_m = _descriptor_messages(out / f"test.no_m{DESCRIPTOR_SET_SUFFIX}")[f"{PACKAGE}.Leaf"]
    no_n = _descriptor_messages(out / f"test.no_n{DESCRIPTOR_SET_SUFFIX}")[f"{PACKAGE}.Leaf"]
    assert _proto_fields(no_m) == {"n": ("int", False)}
    assert _proto_fields(no_n) == {"m": ("string", True)}


@needs_buf
def test_descriptor_set_past_its_size_bound_refuses_the_scope_and_writes_none(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    scopes = _check(
        tmp_path,
        contracts,
        _scope(_variable("leaf", "/$defs/leaf"), name="test.small"),
        _scope(_variable("t", "/$defs/table"), name="test.large"),
    )
    measured = tmp_path / "measured"
    write_descriptor_sets(scopes, measured)
    small, large = (len((measured / f"{s.name}{DESCRIPTOR_SET_SUFFIX}").read_bytes()) for s in scopes)
    assert small < large

    at_bound = tmp_path / "at_bound"
    write_descriptor_sets(scopes, at_bound, max_artifact_bytes=large)
    assert (at_bound / f"test.large{DESCRIPTOR_SET_SUFFIX}").is_file()

    past_bound = tmp_path / "past_bound"
    with pytest.raises(ScopeFileRefused) as refused:
        write_descriptor_sets(scopes, past_bound, max_artifact_bytes=large - 1)
    assert [(f.code, f.path, f.pointer, f.message) for f in refused.value.findings] == [
        (
            LIMIT_EXCEEDED,
            SCOPE_FILE,
            "/scopes/1",
            f"the descriptor set of scope test.large is {large} bytes, past the fixed artifact bound ({large - 1})",
        )
    ]
    assert not list(past_bound.glob(f"*{DESCRIPTOR_SET_SUFFIX}"))


@pytest.mark.parametrize("output", ["1.74.0", "1.75.1", "1.75.0-rc.1", "buf 1.75.0", ""])
def test_descriptor_buf_other_than_the_pinned_version_is_refused(output: str) -> None:
    with pytest.raises(BufVersionError):
        check_buf_version(output)


def test_descriptor_buf_pin_in_mise_is_the_generator_version() -> None:
    check_buf_version(f"{BUF_VERSION}\n")
    check_buf_version(f"v{BUF_VERSION}")
    pinned = tomllib.loads((REPO_ROOT / "mise.toml").read_text(encoding="utf-8"))["tools"]["buf"]
    locked = tomllib.loads((REPO_ROOT / "mise.lock").read_text(encoding="utf-8"))["tools"]["buf"]
    assert pinned == BUF_VERSION
    assert [entry["version"] for entry in locked] == [BUF_VERSION]
    platforms = {key: value for key, value in locked[0].items() if key.startswith("platforms.")}
    assert platforms
    assert all(value["checksum"].startswith("sha256:") for value in platforms.values())


@needs_buf
def test_descriptor_buf_on_path_is_the_pinned_version() -> None:
    check_buf_version()


_PROTO_IMPORT = re.compile(r'\bimport\s+(?:public\s+|weak\s+)?"([^"]+)"')
"""An import statement of a ``.proto`` file, wherever it sits on its line."""


def _well_known_types(path: Path, root: Path) -> list[str]:
    """The ``google/protobuf/*`` files a packaged descriptor set holds or imports, or that a packaged ``.proto``
    is or imports."""
    if path.suffix == DESCRIPTOR_SET_SUFFIX:
        files = descriptor_pb2.FileDescriptorSet.FromString(path.read_bytes()).file
        # cel-expr.binpb names its imports of protobuf's runtime and holds none of them
        keeps_imports = path.name != CEL_EXPR_DESCRIPTOR
        names = [name for file in files for name in (file.name, *(file.dependency if keeps_imports else ()))]
    else:
        names = [path.relative_to(root).as_posix(), *_PROTO_IMPORT.findall(path.read_text(encoding="utf-8"))]
    return sorted(name for name in names if "google/protobuf/" in name)


def test_no_packaged_descriptor_set_or_proto_holds_a_protobuf_well_known_type() -> None:
    """No shipped scope reaches a nullable scalar, so no descriptor set and no ``.proto`` anywhere in the packaged
    tree holds or imports any ``google/protobuf/*`` file, and the package carries no protobuf licence (NOTICE).
    ``cel-expr.binpb`` names the imports of the vendored cel-spec protos but holds none of those files."""
    package = (REPO_ROOT / CEL_OUT).parent
    scanned = sorted(
        path
        for path in package.rglob("*")
        if path.suffix in (DESCRIPTOR_SET_SUFFIX, ".proto") and path.is_file()
    )
    assert {path.suffix for path in scanned} == {DESCRIPTOR_SET_SUFFIX, ".proto"}
    assert any(path.parent != REPO_ROOT / CEL_OUT for path in scanned if path.suffix == ".proto")
    bundling = {path.relative_to(REPO_ROOT).as_posix(): _well_known_types(path, package) for path in scanned}
    assert {path: names for path, names in bundling.items() if names} == {}, (
        "a packaged descriptor set or .proto holds protobuf's well-known types (Copyright 2008 Google Inc., "
        "BSD-3-Clause): restore the BSD-3-Clause attribution (LICENSES/BSD-3-Clause.txt, its REUSE.toml "
        "annotations, the benchhand-contracts LICENSE-protobuf and licence expression) and the NOTICE paragraph "
        "for these files"
    )
    assert WRAPPERS_PROTO.startswith("google/protobuf/")


@pytest.mark.parametrize(
    "text",
    [
        'syntax = "proto3";\nimport "google/protobuf/wrappers.proto";\n',
        'syntax = "proto3"; import "google/protobuf/wrappers.proto";\n',
        'syntax = "proto3";\n  import public "google/protobuf/wrappers.proto";\n',
        'syntax = "proto3";import weak "google/protobuf/wrappers.proto";',
    ],
    ids=["own-line", "after-syntax-on-its-line", "public-indented", "weak-unspaced"],
)
def test_the_guard_finds_a_well_known_type_import_wherever_it_sits(tmp_path: Path, text: str) -> None:
    proto = tmp_path / "nested" / "scope.proto"
    proto.parent.mkdir()
    proto.write_text(text, encoding="utf-8")
    assert _well_known_types(proto, tmp_path) == [WRAPPERS_PROTO]
    proto.write_text(
        'syntax = "proto3"; import "benchhand/contracts/flow/activation.proto";', encoding="utf-8"
    )
    assert _well_known_types(proto, tmp_path) == []


@needs_tsp
@needs_buf
def test_descriptor_drift_reports_a_hand_edited_proto_and_descriptor_set(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    for rel_dir in OUTPUT_DIRS:
        shutil.copytree(REPO_ROOT / rel_dir, tree / rel_dir)
    proto = f"{CEL_OUT}/{PROTO_DIR}/flow.gate/benchhand/contracts/flow/activation.proto"
    descriptor_set = f"{CEL_OUT}/flow.gate{DESCRIPTOR_SET_SUFFIX}"
    edited = tree / proto
    edited.write_text(edited.read_text().replace("string id = 1;", "string id = 2;"))
    flipped = bytearray((tree / descriptor_set).read_bytes())
    flipped[-1] ^= 0x01
    (tree / descriptor_set).write_bytes(bytes(flipped))
    assert drift(tree) == [f"changed  {descriptor_set}", f"changed  {proto}"]


@needs_buf
def test_descriptor_set_of_a_scope_that_reaches_no_message_is_the_empty_set(tmp_path: Path) -> None:
    """A gate decision's status, a string enum of the published decision log, reaches no message, and buf
    builds nothing from an empty tree."""
    decision = f"{CONTRACTS}record/decision.schema.json"
    scopes = _check(
        tmp_path,
        load_contracts(REPO_ROOT / SCHEMAS_OUT),
        _scope(_variable("status", "/$defs/gate_decision/properties/status", decision)),
    )
    assert [(v.name, v.type.cel_name) for v in scopes[0].variables] == [("status", "string")]
    out = tmp_path / "cel"
    write_descriptor_sets(scopes, out)
    assert (out / f"test.scope{DESCRIPTOR_SET_SUFFIX}").read_bytes() == EMPTY_DESCRIPTOR_SET == b""
    assert not (out / PROTO_DIR).exists()


# --- the projection after omissions: imports between contracts and JSON names ---------------------------------


def _cycle_contracts(length: int) -> list[Contract]:
    """``length`` contracts ``test/cycle-<n>.schema.json``, each of whose ``$defs/node`` holds a ``next`` field of
    the next contract's node, the last one's of the first's, and a ``label``."""
    contracts = []
    for number in range(length):
        following = f"cycle-{(number + 1) % length}.schema.json#/$defs/node"
        node = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"label": {"type": "string"}, "next": {"$ref": following}},
        }
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"{CONTRACTS}test/cycle-{number}.schema.json",
            "$defs": {"node": node},
        }
        contracts.append(Contract(f"test/cycle-{number}.schema.json", schema))
    return contracts


def _cycle_variable(number: int = 0) -> dict[str, str]:
    return _variable("node", "/$defs/node", f"{CONTRACTS}test/cycle-{number}.schema.json")


@pytest.mark.parametrize("length", [2, 3])
def test_scope_refuses_contracts_that_import_each_other_in_a_cycle_naming_each_field(
    tmp_path: Path, contracts: list[Contract], length: int
) -> None:
    findings = _refusals(tmp_path, [*contracts, *_cycle_contracts(length)], _scope(_cycle_variable()))
    files = [f"test/cycle-{n}.schema.json" for n in range(length)]
    fields = [f"{file}#/$defs/node/properties/next" for file in files]
    chain = " -> ".join([*files, files[0]])
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (
            NOT_STRUCTURAL,
            "/scopes/0",
            f"{fields[0]}: the contracts import each other in a cycle ({chain}), through this field and "
            + ", ".join(fields[1:]),
        )
    ]


@needs_buf
def test_descriptor_set_of_a_cycle_broken_by_an_omission_builds(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    scopes = _check(
        tmp_path,
        [*contracts, *_cycle_contracts(2)],
        _scope(_cycle_variable(), omit=[{"variable": "node", "path": "next.next"}]),
    )
    write_descriptor_sets(scopes, tmp_path / "cel")
    messages = _descriptor_messages(tmp_path / "cel" / f"test.scope{DESCRIPTOR_SET_SUFFIX}")
    assert {name: _proto_fields(message) for name, message in messages.items()} == {
        "benchhand.contracts.test.cycle_0.Node": {
            "label": ("string", True),
            "next": ("benchhand.contracts.test.cycle_1.Node", True),
        },
        "benchhand.contracts.test.cycle_1.Node": {"label": ("string", True)},
    }


@needs_buf
def test_descriptor_set_of_a_message_that_reaches_itself_in_one_contract_builds(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    scopes = _check(tmp_path, contracts, _scope(_variable("v", "/$defs/tree")))
    write_descriptor_sets(scopes, tmp_path / "cel")
    messages = _descriptor_messages(tmp_path / "cel" / f"test.scope{DESCRIPTOR_SET_SUFFIX}")
    assert _proto_fields(messages[f"{PACKAGE}.Tree"]) == {
        "label": ("string", True),
        "children": (f"list({PACKAGE}.Tree)", False),
    }


def test_scope_refuses_two_fields_with_one_json_name_naming_both(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    findings = _refusals(tmp_path, contracts, _scope(_variable("v", "/$defs/json_name_collision")))
    holder = f"{SHAPES}#/$defs/json_name_collision/properties"
    assert [(f.code, f.pointer, f.message) for f in findings] == [
        (
            NOT_STRUCTURAL,
            "/scopes/0",
            f"{holder}/fooBar: it and {holder}/foo_bar have the same JSON name fooBar, which proto3 refuses in "
            "one message",
        )
    ]


def test_scope_omission_of_one_of_two_fields_with_one_json_name_clears_the_refusal(
    tmp_path: Path, contracts: list[Contract]
) -> None:
    omit = [{"variable": "v", "path": "foo_bar"}]
    (scope,) = _check(tmp_path, contracts, _scope(_variable("v", "/$defs/json_name_collision"), omit=omit))
    assert list(_fields(scope, f"{PACKAGE}.JsonNameCollision")) == ["fooBar"]


_JSON_NAME_PAIRS = [
    ("foo_bar", "fooBar"),
    ("foo__bar", "foo_bar"),
    ("x_1", "x1"),
    ("_foo", "Foo"),
    ("foo_", "foo"),
    ("a1b", "a_1b"),
    ("foobar", "fooBar"),
    ("FOO", "foo"),
    ("foo_bar", "foobar"),
    ("a_1b", "a1B"),
]


@needs_buf
@pytest.mark.parametrize(("first", "second"), _JSON_NAME_PAIRS, ids=["-".join(p) for p in _JSON_NAME_PAIRS])
def test_scope_json_name_matches_what_buf_refuses(tmp_path: Path, first: str, second: str) -> None:
    (tmp_path / "m.proto").write_text(
        f'syntax = "proto3";\npackage t;\nmessage M {{\n  string {first} = 1;\n  string {second} = 2;\n}}\n'
    )
    built = subprocess.run(
        [BUF_COMMAND, "build", ".", "--config", '{"version":"v2"}', "-o", "-"],
        capture_output=True,
        cwd=tmp_path,
        check=False,
        timeout=60,
    )
    assert (built.returncode != 0) == (proto_json_name(first) == proto_json_name(second))


# === each scope's profile manifest and cel-go env YAML (CP-5) ===============================================

_R5_EXTENSIONS = [
    {"name": "math", "version": 2},
    {"name": "optional", "version": 1},
    {"name": "lists", "version": 2},
    {"name": "sets", "version": 0},
]
"""Research R5: the first profile's extensions, in cel-go's numbering (FR-008)."""
_CEL_GO_CONFIG_KEYS = frozenset(
    {"name", "description", "container", "imports", "stdlib", "extensions", "context_variable"}
    | {"variables", "functions", "validators", "features", "limits"}
)
"""The YAML keys of ``env.Config`` in cel-go v0.33.4 (``common/env/env.go``), the version the scope file pins."""
_CEL_GO_CROSS_TYPE_FEATURE = "cel.feature.cross_type_numeric_comparisons"
"""cel-go v0.33.4's name for the feature (``cel/options.go``, ``featureIDsToNames``), written here, not imported
from the emitter, so a typo there fails the test."""
_CEL_GO_HOMOGENEOUS_VALIDATOR = "cel.validator.homogeneous_literals"
"""cel-go v0.33.4's name for the validator (``cel/validator.go``, ``homogeneousValidatorName``)."""


def _shipped_scopes() -> tuple[TypedScope, ...]:
    return _typed_scopes(REPO_ROOT / CONTRACTS_DIR / SCOPE_FILE_NAME, load_contracts(REPO_ROOT / SCHEMAS_OUT))


def _shipped_profile() -> dict[str, Any]:
    return load_scope_file(
        REPO_ROOT / CONTRACTS_DIR / SCOPE_FILE_NAME, load_contracts(REPO_ROOT / SCHEMAS_OUT)
    ).profile


def _committed_manifest(scope_name: str) -> dict[str, Any]:
    return json.loads((REPO_ROOT / CEL_OUT / f"{scope_name}{PROFILE_SUFFIX}").read_text(encoding="utf-8"))


def test_profile_of_each_shipped_scope_validates_and_holds_its_descriptor_set_hash() -> None:
    scopes = _shipped_scopes()
    assert scopes
    settings = _shipped_profile()
    for scope in scopes:
        manifest = _committed_manifest(scope.name)
        assert violations(PROFILE_SCHEMA_ID, manifest) == [], scope.name
        BenchhandCelEnvironmentProfileManifestProvisional.model_validate(manifest)
        descriptor_set = (REPO_ROOT / CEL_OUT / f"{scope.name}{DESCRIPTOR_SET_SUFFIX}").read_bytes()
        assert manifest["descriptor_set"] == {
            "file": f"{scope.name}{DESCRIPTOR_SET_SUFFIX}",
            "sha256": hashlib.sha256(descriptor_set).hexdigest(),
        }
        assert manifest["name"] == scope.name
        assert manifest["extensions"] == _R5_EXTENSIONS
        assert manifest["options"] == {
            "cross_type_numeric_comparisons": False,
            "homogeneous_aggregate_literals": False,
        }
        assert all(value is False for value in manifest["options"].values())
        assert manifest["checkers_of_record"] == settings["checkers_of_record"]
        assert manifest["container"] == settings["container"]
        assert manifest["variables"] == [{"name": v.name, "type": v.type.cel_name} for v in scope.variables]
        path = manifest_path(scope.name)
        contracts = load_contracts(REPO_ROOT / SCHEMAS_OUT)
        assert check_declared_types(scope, manifest["variables"], contracts, path) == []
        profile_canonical_json(manifest, path)


@needs_buf
def test_profile_write_reproduces_the_committed_manifests_and_env_yaml_byte_for_byte(tmp_path: Path) -> None:
    scopes = _shipped_scopes()
    settings = _shipped_profile()
    for run in ("first", "second"):
        out = tmp_path / run
        write_descriptor_sets(scopes, out)
        write_profiles(scopes, settings, out)
        for scope in scopes:
            for suffix in (PROFILE_SUFFIX, ENV_SUFFIX):
                name = f"{scope.name}{suffix}"
                assert (out / name).read_bytes() == (REPO_ROOT / CEL_OUT / name).read_bytes(), (
                    f"{name} is stale or not deterministic: run just contracts"
                )


def test_profile_env_yaml_of_each_shipped_scope_is_the_cel_go_env_config_of_its_manifest() -> None:
    for scope in _shipped_scopes():
        manifest = _committed_manifest(scope.name)
        text = (REPO_ROOT / CEL_OUT / f"{scope.name}{ENV_SUFFIX}").read_text(encoding="utf-8")
        config = yaml.safe_load(text)
        assert set(config) <= _CEL_GO_CONFIG_KEYS
        assert config == {
            "name": scope.name,
            "extensions": [{"name": e["name"], "version": str(e["version"])} for e in _R5_EXTENSIONS],
            "variables": [{"name": v["name"], "type_name": v["type"]} for v in manifest["variables"]],
            "features": [{"name": _CEL_GO_CROSS_TYPE_FEATURE, "enabled": False}],
        }
        assert text == env_yaml(manifest)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"container": "benchhand.contracts"}, {"container": "benchhand.contracts"}),
        ({"extensions": []}, {"extensions": None}),
        (
            {"options": {"cross_type_numeric_comparisons": True, "homogeneous_aggregate_literals": False}},
            {"features": [{"name": _CEL_GO_CROSS_TYPE_FEATURE, "enabled": True}]},
        ),
        (
            {"options": {"cross_type_numeric_comparisons": False, "homogeneous_aggregate_literals": True}},
            {"validators": [{"name": _CEL_GO_HOMOGENEOUS_VALIDATOR}]},
        ),
        (
            {"options": {"cross_type_numeric_comparisons": True, "homogeneous_aggregate_literals": True}},
            {
                "features": [{"name": _CEL_GO_CROSS_TYPE_FEATURE, "enabled": True}],
                "validators": [{"name": _CEL_GO_HOMOGENEOUS_VALIDATOR}],
            },
        ),
    ],
    ids=["container", "no-extensions", "cross-type-true", "homogeneous-true", "options-true"],
)
def test_profile_env_yaml_maps_container_extensions_and_options_as_cel_go_declares_them(
    change: dict[str, Any], expected: dict[str, Any]
) -> None:
    """An empty container or extension list is left out, as cel-go's ``omitempty`` does; ``None`` in
    ``expected`` marks a key left out."""
    manifest = {**_committed_manifest("flow.edge"), **change}
    config = yaml.safe_load(env_yaml(manifest))
    assert set(config) <= _CEL_GO_CONFIG_KEYS
    base = {
        "name": "flow.edge",
        "extensions": [{"name": e["name"], "version": str(e["version"])} for e in _R5_EXTENSIONS],
        "variables": [
            {"name": "record", "type_name": f"{_ACTIVATION_PACKAGE}.RecordFacts"},
            {"name": "critique", "type_name": f"{_ACTIVATION_PACKAGE}.CritiqueFacts"},
        ],
        "features": [{"name": _CEL_GO_CROSS_TYPE_FEATURE, "enabled": False}],
    }
    merged = {key: value for key, value in {**base, **expected}.items() if value is not None}
    assert config == merged


def _cel_env(out: Path, scope_name: str) -> tuple[cel.Env, descriptor_pool.DescriptorPool]:
    """A cel-expr-python environment built from the scope's generated env YAML and descriptor set."""
    pool = descriptor_pool.DescriptorPool()
    descriptor_set = (out / f"{scope_name}{DESCRIPTOR_SET_SUFFIX}").read_bytes()
    for file in descriptor_pb2.FileDescriptorSet.FromString(descriptor_set).file:
        pool.Add(file)
    config = cel.NewEnvConfigFromYaml((out / f"{scope_name}{ENV_SUFFIX}").read_text(encoding="utf-8"))
    return cel.NewEnv(descriptor_pool=pool, config=config), pool


def _message(pool: descriptor_pool.DescriptorPool, type_name: str, value: dict[str, Any]) -> object:
    message_class = message_factory.GetMessageClass(pool.FindMessageTypeByName(type_name))
    return json_format.ParseDict(value, message_class(), ignore_unknown_fields=True, descriptor_pool=pool)


def test_profile_env_yaml_builds_a_cel_expr_python_env_with_the_r5_extensions_and_no_cross_type_compare() -> (
    None
):
    env, pool = _cel_env(REPO_ROOT / CEL_OUT, "flow.gate")
    gate = _committed_types(REPO_ROOT / CEL_OUT, "flow.gate")["gate"]
    data = {"gate": _message(pool, gate, {"id": "G1"})}
    expression = (
        'gate.id == "G1" && math.greatest(1, 2) == 2 && [2, 1].sort() == [1, 2] '
        "&& sets.contains([1, 2], [1]) && optional.of(1).hasValue()"
    )
    assert env.compile(expression).eval(data=data).value() is True
    with pytest.raises(RuntimeError, match="no matching overload"):
        env.compile("1 == 1.0")


_ACTIVATION_PACKAGE = f"{PROTO_ROOT}.flow.activation"


@pytest.mark.parametrize(
    ("scope_name", "variable", "message"),
    [("flow.edge", "critique", "CritiqueFacts"), ("flow.gate", "light_review", "LightReviewFacts")],
)
def test_profile_presence_of_a_wrapped_findings_list_is_false_when_absent_and_true_when_empty(
    scope_name: str, variable: str, message: str
) -> None:
    """Flow.Activation wraps each findings list in an optional message (``{items}``), so ``has()`` tells findings
    not yet returned from a review that returned none (FR-060), under proto semantics over the committed
    descriptor set of the scope that reads it."""
    out = REPO_ROOT / CEL_OUT
    env, pool = _cel_env(out, scope_name)
    types = _committed_types(out, scope_name)
    assert types[variable] == f"{_ACTIVATION_PACKAGE}.{message}"
    program = env.compile(f"has({variable}.findings)")
    for value, present in [({}, False), ({"findings": {"items": []}}, True)]:
        data = {name: _message(pool, type_name, {}) for name, type_name in types.items()}
        data[variable] = _message(pool, types[variable], value)
        assert program.eval(data=data).value() is present, value


def _committed_types(out: Path, scope_name: str) -> dict[str, str]:
    manifest = json.loads((out / f"{scope_name}{PROFILE_SUFFIX}").read_text(encoding="utf-8"))
    return {variable["name"]: variable["type"] for variable in manifest["variables"]}


def _scalar_scope(name: str = "test.scope") -> TypedScope:
    return TypedScope(name, (TypedVariable("level", CelType("scalar", "int")),), ())


def _written(out: Path) -> list[str]:
    return sorted(p.name for p in out.iterdir() if p.name.endswith((PROFILE_SUFFIX, ENV_SUFFIX)))


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"extensions": [{"name": "math", "version": 2**53}]}, "/extensions/0/version"),
        ({"container": "benchhand.k\u00fcche"}, "/container"),
        (
            {"checkers_of_record": [{"engine": "cel-expr-python", "version": 0.5}]},
            "/checkers_of_record/0/version",
        ),
    ],
    ids=["integer-past-2^53-1", "non-ascii", "float"],
)
def test_profile_outside_the_fr_009_subset_is_refused_and_no_profile_is_written(
    tmp_path: Path, change: dict[str, Any], pointer: str
) -> None:
    out = tmp_path / "cel"
    out.mkdir()
    for name in ("test.good", "test.scope"):
        (out / f"{name}{DESCRIPTOR_SET_SUFFIX}").write_bytes(EMPTY_DESCRIPTOR_SET)
    scopes = (_scalar_scope("test.good"), _scalar_scope())
    with pytest.raises(ScopeFileRefused) as refused:
        write_profiles(scopes, {**PROFILE, **change}, out)
    assert [(f.code, f.path, f.pointer) for f in refused.value.findings] == [
        (NOT_CANONICAL, manifest_path("test.good"), pointer),
        (NOT_CANONICAL, manifest_path("test.scope"), pointer),
    ]
    assert _written(out) == []


def test_profile_manifest_past_its_size_bound_is_refused_and_no_profile_is_written(tmp_path: Path) -> None:
    out = tmp_path / "cel"
    out.mkdir()
    (out / f"test.scope{DESCRIPTOR_SET_SUFFIX}").write_bytes(EMPTY_DESCRIPTOR_SET)
    scopes = (_scalar_scope(),)
    size = len(manifest_text(profile_manifest(scopes[0], PROFILE, EMPTY_DESCRIPTOR_SET)).encode())
    with pytest.raises(ScopeFileRefused) as refused:
        write_profiles(scopes, PROFILE, out, max_artifact_bytes=size - 1)
    assert [(f.code, f.path, f.message) for f in refused.value.findings] == [
        (
            LIMIT_EXCEEDED,
            manifest_path("test.scope"),
            f"the manifest of scope test.scope is {size} bytes, past the fixed artifact bound ({size - 1})",
        )
    ]
    assert _written(out) == []
    write_profiles(scopes, PROFILE, out, max_artifact_bytes=size)
    assert _written(out) == [f"test.scope{ENV_SUFFIX}", f"test.scope{PROFILE_SUFFIX}"]


def test_profile_shares_no_object_with_the_scope_file_settings() -> None:
    settings = copy.deepcopy(PROFILE)
    manifest = profile_manifest(_scalar_scope(), settings, EMPTY_DESCRIPTOR_SET)
    manifest["extensions"][0]["version"] = 9
    manifest["checkers_of_record"][0]["version"] = "9.9.9"
    manifest["options"]["cross_type_numeric_comparisons"] = True
    assert settings == PROFILE


@needs_tsp
@needs_buf
def test_profile_drift_reports_a_hand_edited_manifest_and_env_yaml(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    for rel_dir in OUTPUT_DIRS:
        shutil.copytree(REPO_ROOT / rel_dir, tree / rel_dir)
    manifest = f"{CEL_OUT}/flow.gate{PROFILE_SUFFIX}"
    env = f"{CEL_OUT}/flow.gate{ENV_SUFFIX}"
    edited = tree / manifest
    edited.write_text(edited.read_text().replace('"version": 0', '"version": 1'))
    edited = tree / env
    edited.write_text(edited.read_text().replace("enabled: false", "enabled: true"))
    assert drift(tree) == [f"changed  {env}", f"changed  {manifest}"]


# --- the packaged declarations -------------------------------------------------------------------------------


def _shipped_declarations() -> tuple[dict[str, Any], ...]:
    return load_scope_file(
        REPO_ROOT / CONTRACTS_DIR / SCOPE_FILE_NAME, load_contracts(REPO_ROOT / SCHEMAS_OUT)
    ).declarations


def test_declaration_of_each_shipped_scope_is_its_scope_file_entry_byte_for_byte(tmp_path: Path) -> None:
    """Each committed ``<scope>.declaration.json`` is what ``write_declarations`` writes from
    ``contracts/cel/scopes.yaml``, it validates as ``Cel.Scope.ScopeDeclaration``, and no other is packaged."""
    declarations = _shipped_declarations()
    write_declarations(declarations, tmp_path)
    names = [declaration["name"] for declaration in declarations]
    packaged = sorted(p.name for p in (REPO_ROOT / CEL_OUT).iterdir() if p.name.endswith(DECLARATION_SUFFIX))
    assert packaged == sorted(f"{name}{DECLARATION_SUFFIX}" for name in names)
    for declaration in declarations:
        file = f"{declaration['name']}{DECLARATION_SUFFIX}"
        committed = (REPO_ROOT / CEL_OUT / file).read_bytes()
        assert (tmp_path / file).read_bytes() == committed, f"{file} is stale: run just contracts"
        assert json.loads(committed) == declaration
        assert violations(SCOPE_DECLARATION_SCHEMA_ID, json.loads(committed)) == []


# The Flow.Activation model of each slot the shipped scope file types (spec 001, research R2). The approval-scope
# selector waits on spec 16's node (bhn-efb0) and the design parameters on spec 005's parameters (002 B10).
_SLOT_ACTIVATIONS = {
    "gate_requirement": "GateActivation",
    "edge_guard": "EdgeActivation",
    "void_scope": "VoidScopeActivation",
    "stage_check": "StageCheckActivation",
    "approval_scope_selector": "ReapprovalScopeActivation",
    "checks_by_iteration": "ChecksByIterationActivation",
    "dispatch": "DispatchActivation",
    "fidelity": "FidelityActivation",
    "rigor": "RigorActivation",
}


def test_each_shipped_scope_reads_every_field_of_its_slots_flow_activation_model() -> None:
    """``contracts/cel/scopes.yaml`` types each slot of ``ScopeSlot`` once, but the design parameters (FR-002).
    Each scope's variables are the top-level fields of its slot's ``Flow.Activation`` model, in order, each pointing at that field's node of the published activation schema, and nothing is
    omitted."""
    activation_id = f"{CONTRACTS}flow/activation.schema.json"
    schemas = REPO_ROOT / SCHEMAS_OUT
    activation = json.loads((schemas / "flow" / "activation.schema.json").read_text(encoding="utf-8"))
    scope_contract = json.loads((schemas / "cel" / "scope.schema.json").read_text(encoding="utf-8"))
    declarations = _shipped_declarations()
    slots = set(scope_contract["$defs"]["ScopeSlot"]["enum"])
    assert slots - set(_SLOT_ACTIVATIONS) == {"design_parameters"}
    assert sorted(declaration["slot"] for declaration in declarations) == sorted(_SLOT_ACTIVATIONS)
    for declaration in declarations:
        model = _SLOT_ACTIVATIONS[declaration["slot"]]
        fields = list(activation["$defs"][model]["properties"])
        assert [variable["name"] for variable in declaration["variables"]] == fields, declaration["name"]
        assert [(variable["schema"], variable["pointer"]) for variable in declaration["variables"]] == [
            (activation_id, f"/$defs/{model}/properties/{name}") for name in fields
        ]
        assert declaration["omit"] == []


def test_declaration_shares_no_object_with_the_scope_file_entry() -> None:
    [entry, *_] = _shipped_declarations()
    original = copy.deepcopy(entry)
    declaration = scope_declaration(entry)
    declaration["variables"][0]["pointer"] = "/properties/qty"
    declaration["omit"].append({"variable": "x", "path": "y"})
    assert entry == original


def test_declaration_past_its_size_bound_is_refused_and_no_declaration_is_written(tmp_path: Path) -> None:
    declarations = _shipped_declarations()
    sizes = [len(manifest_text(scope_declaration(d)).encode()) for d in declarations]
    bound = max(sizes) - 1
    with pytest.raises(ScopeFileRefused) as refused:
        write_declarations(declarations, tmp_path, max_artifact_bytes=bound)
    assert [(f.code, f.path) for f in refused.value.findings] == [
        (LIMIT_EXCEEDED, declaration_path(d["name"]))
        for d, size in zip(declarations, sizes, strict=True)
        if size > bound
    ]
    assert list(tmp_path.iterdir()) == []


@needs_tsp
@needs_buf
def test_declaration_drift_reports_a_hand_edited_declaration(tmp_path: Path) -> None:
    """The drift check ties each packaged declaration to ``contracts/cel/scopes.yaml``: pointing ``critique`` at
    ``record`` by hand is reported, and no profile changes with it."""
    tree = tmp_path / "tree"
    for rel_dir in OUTPUT_DIRS:
        shutil.copytree(REPO_ROOT / rel_dir, tree / rel_dir)
    declaration = f"{CEL_OUT}/flow.edge{DECLARATION_SUFFIX}"
    edited = tree / declaration
    text = edited.read_text()
    pointer = '"pointer": "/$defs/EdgeActivation/properties/critique"'
    assert text.count(pointer) == 1
    edited.write_text(text.replace(pointer, '"pointer": "/$defs/EdgeActivation/properties/record"'))
    assert drift(tree) == [f"changed  {declaration}"]


@needs_tsp
@needs_buf
def test_profile_setting_that_cel_profile_refuses_stops_generation_and_writes_nothing(tmp_path: Path) -> None:
    """The manifests take their settings from the one read of the scope file that its contract accepted, so a
    setting ``Cel.Profile`` refuses never reaches a manifest."""
    contracts_dir = tmp_path / CONTRACTS_DIR
    source = REPO_ROOT / CONTRACTS_DIR
    shutil.copytree(source, contracts_dir, ignore=shutil.ignore_patterns("node_modules", "tsp-output"))
    (contracts_dir / "node_modules").symlink_to(source / "node_modules")
    scope_file = contracts_dir / SCOPE_FILE_NAME
    text = scope_file.read_text()
    assert text.count("homogeneous_aggregate_literals: false") == 1
    scope_file.write_text(
        text.replace("homogeneous_aggregate_literals: false", "homogeneous_aggregate_literals: true")
    )
    tree = tmp_path / "tree"
    with pytest.raises(ScopeFileRefused) as refused:
        generate(tree, contracts_dir)
    assert [(f.code, f.pointer) for f in refused.value.findings] == [
        (FILE_INVALID, "/profile/options/homogeneous_aggregate_literals")
    ]
    assert not tree.exists()
    with pytest.raises(ScopeFileRefused):
        drift(tree, contracts_dir)
