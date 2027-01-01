# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A scope's packaged declaration checked against the scope's loaded profile, before ``CelHost.eval`` validates
an activation by it (spec 002, FR-027).

``CelHost`` reads each scope's ``Cel.Scope.ScopeDeclaration`` from the package, beside its profile
(``profile.read_scope_declaration``); the generator writes both from ``contracts/cel/scopes.yaml``, and the drift
check holds them to it. No caller supplies a declaration. The profile is the verified packaged artifact, so the
declaration is used only when it describes the scope the profile was generated from:

- it declares the profile's variables, by name;
- each message-typed variable's schema node gives, by the generator's naming rule, the message the profile types
  the variable as, and that message's fields are the node's properties less the variable's top-level omissions;
- each primitive-typed variable's schema node has the JSON type of the variable's CEL type.

The schema node is the one ``pointer`` names in the published schema ``schema``, through a chain of nodes that
hold only a ``$ref``. The pointer is decoded once into canonical tokens (``pointer_tokens``), and the same tokens
are screened and resolved. Any other shape is refused rather than guessed: a pointer through ``oneOf``, ``anyOf``
or ``allOf`` in any spelling, a ``$ref`` beside other keywords, a node that isn't a sealed object, and a
combinator branch that carries a shape. The profile records only each variable's type, not its schema node, so
the fully sound check would put the schema and pointer on ``Cel.Profile.VariableDeclaration``; this one mirrors
the generator's naming instead, and a drift test holds the two together over every scope of
``contracts/cel/scopes.yaml``.

Stated limit, closed: the declaration is packaged data, generated beside the profile, and ``CelHost`` reads it only
from the installed distribution, so no caller can point a variable at another schema node. This check binds a
message variable by its derived name and field set, and a primitive variable only by its JSON type; the packaging,
not this check, binds a primitive to its exact node.

Stated limit: declarations are trusted installed-wheel data. Generation and the drift check keep them consistent
with ``contracts/cel/scopes.yaml``, but the profile digest doesn't cover them, so it neither authenticates their
contents nor detects one replaced after install (spec 003, FR-063).
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator, Mapping
from typing import Any
from urllib.parse import unquote, urljoin

from benchhand_contracts.models.cel.profile_schema import PrimitiveType
from benchhand_contracts.models.cel.scope_schema import ScopeDeclaration, ScopeVariable
from benchhand_contracts.schema_ids import ID_PREFIX
from benchhand_contracts.validation import schema_at
from google.protobuf.descriptor import Descriptor

from benchhand_core.cel.findings import ACTIVATION_INVALID, eval_finding
from benchhand_core.cel.profile import EnvironmentProfile
from benchhand_core.record.finding import Finding

CONTRACTS_BASE = ID_PREFIX
SCHEMA_SUFFIX = ".schema.json"
PROTO_ROOT = "benchhand.contracts"

DECLARATION_MISMATCH = "the scope's declaration doesn't match its profile's variables, so it can't be used"

# A fixed bound, not a setting. It equals contracts_gen.cel_scopes.MAX_WALK_DEPTH, so the check refuses at the same depth the
# generator does.
MAX_SCHEMA_HOPS = 64
"""How many ``$ref`` hops, and how many nested combinators, the check follows before it refuses."""

_REF_ONLY_KEYS = frozenset({"$ref", "description", "title", "$comment"})
_SHAPE_KEYWORDS = frozenset(
    {"type", "properties", "patternProperties", "additionalProperties", "items", "prefixItems", "$ref"}
    | {"enum", "const"}
)
"""``contracts_gen.cel_scopes._SHAPE_KEYWORDS``: the keywords that give a node a shape."""
_COMBINATORS = ("oneOf", "anyOf", "allOf")
_BAD_ESCAPE = re.compile(r"~(?![01])")
_INDEX = re.compile(r"0|[1-9][0-9]*")
_JSON_TYPES = {
    PrimitiveType.int: "integer",
    PrimitiveType.double: "number",
    PrimitiveType.string: "string",
    PrimitiveType.bool: "boolean",
}
"""The JSON type of each CEL primitive the generator types a schema scalar as; any other primitive is refused."""


class _Unresolved(Exception):
    """A schema node the check can't stand behind."""


def declaration_refusals(
    manifest: EnvironmentProfile, messages: Mapping[str, Descriptor], declaration: ScopeDeclaration
) -> list[Finding]:
    """Every way ``declaration`` fails to describe the scope of ``manifest``, whose message-typed variables have
    the descriptors ``messages``; ``[]`` when it describes it. Each finding is ``cel.activation.invalid`` with a
    fixed message naming the variable."""
    scope = manifest.name
    declared = [variable.name for variable in declaration.variables]
    if declaration.name != scope or sorted(declared) != sorted(v.name for v in manifest.variables):
        return [eval_finding(ACTIVATION_INVALID, scope, DECLARATION_MISMATCH)]
    types = {variable.name: variable.type for variable in manifest.variables}
    found = []
    for variable in declaration.variables:
        omitted = {omit.path for omit in declaration.omit if omit.variable == variable.name}
        try:
            matches = _matches(variable, types[variable.name], messages, omitted)
        except _Unresolved:
            matches = False
        if not matches:
            message = (
                f"the schema node of variable {variable.name} isn't the one its profile types it by, "
                "so the scope's declaration can't be used"
            )
            found.append(eval_finding(ACTIVATION_INVALID, scope, message))
    return found


def _matches(
    variable: ScopeVariable,
    type_name: PrimitiveType | str,
    messages: Mapping[str, Descriptor],
    omitted: set[str],
) -> bool:
    schema_id, tokens, node = _schema_node(variable.schema_, variable.pointer)
    if _combinator_shape(node):
        return False
    if isinstance(type_name, PrimitiveType):
        expected = _JSON_TYPES.get(type_name)
        return expected is not None and _scalar_json_type(node) == expected
    properties = node.get("properties")
    if node.get("additionalProperties") is not False or not isinstance(properties, dict):
        return False
    if "patternProperties" in node or _message_name(schema_id, tokens) != type_name:
        return False
    fields = {field.name for field in messages[variable.name].fields}
    return fields == set(properties) - omitted


def _scalar_json_type(node: dict[str, Any]) -> str | None:
    """The JSON type of a scalar node: its ``type``, or for an ``enum`` or ``const`` without one the one type its
    values share, as ``contracts_gen.cel_scopes._untyped_values`` types it (FR-005). An integer beside a fraction
    reads ``number``. Mixed types, no value, or a ``null`` value give ``None``, so the declaration is refused."""
    if "type" in node:
        declared = node["type"]
        return declared if isinstance(declared, str) else None
    values = (
        node["enum"] if isinstance(node.get("enum"), list) else [node["const"]] if "const" in node else []
    )
    kinds = {_value_type(value) for value in values}
    if kinds == {"integer", "number"}:
        kinds = {"number"}
    if len(kinds) != 1:
        return None
    (kind,) = kinds
    return kind


def _value_type(value: object) -> str | None:
    """The scalar JSON type of an ``enum`` or ``const`` value, an integral float an ``integer``; ``None`` for any
    other value, ``null`` included."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "integer" if value.is_integer() else "number"
    return "string" if isinstance(value, str) else None


def _schema_node(schema_id: str, pointer: str) -> tuple[str, list[str], dict[str, Any]]:
    """The node ``pointer`` names in ``schema_id``, through a chain of ``$ref``-only nodes, with the schema and
    the canonical pointer tokens it is at. Raises ``_Unresolved`` for anything else."""
    for _ in range(MAX_SCHEMA_HOPS):
        if not schema_id.startswith(CONTRACTS_BASE) or not schema_id.endswith(SCHEMA_SUFFIX):
            raise _Unresolved
        tokens = pointer_tokens(pointer)
        if any(token in _COMBINATORS for token in tokens):
            raise _Unresolved
        node = _resolved(schema_id, tokens)
        if "$ref" not in node:
            return schema_id, tokens, node
        reference = node["$ref"]
        if not node.keys() <= _REF_ONLY_KEYS or not isinstance(reference, str):
            raise _Unresolved
        schema_id, _, pointer = urljoin(schema_id, reference).partition("#")
    raise _Unresolved


def pointer_tokens(pointer: str) -> list[str]:
    """The reference tokens of ``pointer``, a JSON Pointer as a URI fragment holds it (RFC 6901, section 6):
    percent-decoded once, split at ``/``, and each token unescaped (``~1`` is ``/``, ``~0`` is ``~``). The same
    tokens are screened and resolved, so no spelling of a pointer reaches a node its canonical form is refused
    at. Raises ``_Unresolved`` for a pointer that doesn't decode, doesn't start at the root, or holds a ``~``
    that isn't an escape."""
    try:
        decoded = unquote(pointer, errors="strict")
    except UnicodeDecodeError:
        raise _Unresolved from None
    if not decoded:
        return []
    if not decoded.startswith("/"):
        raise _Unresolved
    tokens = decoded.split("/")[1:]
    if any(_BAD_ESCAPE.search(token) for token in tokens):
        raise _Unresolved
    return [token.replace("~1", "/").replace("~0", "~") for token in tokens]


def _resolved(schema_id: str, tokens: list[str]) -> dict[str, Any]:
    """The node at ``tokens`` in the published schema ``schema_id``, walked from its root."""
    try:
        node: Any = schema_at(schema_id)
    except Exception:  # any resolution failure of a declared schema refuses, with fixed text
        raise _Unresolved from None
    for token in tokens:
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and _INDEX.fullmatch(token) and int(token) < len(node):
            node = node[int(token)]
        else:
            raise _Unresolved
    if not isinstance(node, dict):
        raise _Unresolved
    return node


def _combinator_shape(node: dict[str, Any]) -> bool:
    """Whether a ``oneOf``, ``anyOf`` or ``allOf`` branch of ``node``, at any depth, carries a shape. Too deep a
    nesting counts as one."""
    pending: list[tuple[Any, int]] = [
        (branch, 1) for key in _COMBINATORS for branch in _branches(node.get(key))
    ]
    while pending:
        branch, depth = pending.pop()
        if depth > MAX_SCHEMA_HOPS:
            return True
        if not isinstance(branch, dict):
            continue
        if _SHAPE_KEYWORDS & branch.keys():
            return True
        pending.extend((inner, depth + 1) for key in _COMBINATORS for inner in _branches(branch.get(key)))
    return False


def _branches(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


# --- the generator's message naming ---------------------------------------------------------------------------


def _message_name(schema_id: str, tokens: list[str]) -> str:
    """The full name of the message that types the object node at ``tokens`` in ``schema_id``. It mirrors
    ``contracts_gen.cel_scopes.message_name``, whose module docstring states the rule."""
    rel_path = schema_id.removeprefix(CONTRACTS_BASE)
    package = rel_path.removesuffix(SCHEMA_SUFFIX).replace("/", ".").replace("-", "_")
    if len(tokens) >= 2 and tokens[0] == "$defs":
        name, rest = _pascal(tokens[1]), tokens[2:]
    else:
        name, rest = _pascal(posixpath.basename(rel_path).removesuffix(SCHEMA_SUFFIX)), tokens
    return f"{PROTO_ROOT}.{package}.{name}{''.join(_name_parts(rest))}"


def _name_parts(tokens: list[str]) -> Iterator[str]:
    position = 0
    while position < len(tokens):
        token = tokens[position]
        if token in ("properties", "$defs") and position + 1 < len(tokens):
            yield _pascal(tokens[position + 1])
            position += 2
        else:
            yield {"items": "Item", "additionalProperties": "Value"}.get(token, _pascal(token))
            position += 1


def _pascal(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[_\-.]", name) if part)
