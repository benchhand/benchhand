# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The structural walk: it types the variables of one scope by ADR-0020's table, collecting the messages they
reach and the refusals."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from benchhand_contracts.finding import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from .cel_scopes_model import (
    _ANNOTATION_KEYWORDS,
    _IDENTIFIER,
    _REF_KEYWORD,
    _SCALARS,
    _SHAPE_KEYWORDS,
    _STRING,
    _STRING_KEYWORDS,
    _UNION_NAMES,
    _UNIONS,
    _WALK_ACTION,
    LIMIT_EXCEEDED,
    MAX_WALK_DEPTH,
    NOT_STRUCTURAL,
    SCOPE_FILE,
    CelType,
    Location,
    MessageField,
    MessageType,
    TypedScope,
    TypedVariable,
)
from .cel_scopes_names import message_name
from .cel_scopes_schemas import _ProfileTerms, _Schemas


class _Refusal(Exception):
    def __init__(self, code: str, location: Location, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.location = location
        self.reason = reason


def _not_structural(location: Location, reason: str) -> _Refusal:
    return _Refusal(NOT_STRUCTURAL, location, reason)


def _walk_finding(refusal: _Refusal, pointer: str) -> Finding:
    return Finding(
        code=refusal.code,
        severity=Severity.error,
        path=SCOPE_FILE,
        pointer=pointer,
        message=f"{refusal.location}: {refusal.reason}",
        action=_WALK_ACTION,
    )


@dataclass
class _Draft:
    full_name: str
    source: Location
    fields: list[MessageField] = field(default_factory=list)


class _Walk:
    """Types the variables of one scope, collecting every message they reach and every refusal."""

    def __init__(
        self, schemas: _Schemas, terms: _ProfileTerms, omitted: frozenset[tuple[Location, str]], pointer: str
    ) -> None:
        self.schemas = schemas
        self.terms = terms
        self.omitted = omitted
        self.scope_pointer = pointer
        self.pointer = pointer
        self.drafts: dict[Location, _Draft] = {}
        self.variables: list[TypedVariable] = []
        self.findings: list[Finding] = []
        self._recorded: set[tuple[str, str]] = set()

    def variable(self, name: str, root: Location, pointer: str) -> None:
        self.pointer = pointer
        try:
            self.variables.append(TypedVariable(name, self.type_of(self.schemas.node(root), root, 0)))
        except _Refusal as refusal:
            self.record(refusal)

    def typed_scope(self, scope: dict[str, Any]) -> TypedScope:
        messages = sorted(self.drafts.values(), key=lambda draft: draft.full_name)
        return TypedScope(
            name=scope["name"],
            variables=tuple(self.variables),
            messages=tuple(
                MessageType(draft.full_name, draft.source, tuple(draft.fields)) for draft in messages
            ),
        )

    def record(self, refusal: _Refusal) -> None:
        """One finding per schema node and code in the scope: the first diagnostic, at the first pointer that
        reached the node."""
        key = (refusal.code, str(refusal.location))
        if key not in self._recorded:
            self._recorded.add(key)
            self.findings.append(_walk_finding(refusal, self.pointer))

    def type_of(self, node: Any, location: Location, depth: int) -> CelType:
        if depth > MAX_WALK_DEPTH:
            raise _Refusal(LIMIT_EXCEEDED, location, f"the walk passes {MAX_WALK_DEPTH} nested schema nodes")
        if not isinstance(node, dict) or not _has_shape(node, location):
            raise _not_structural(location, "an untyped node (true or {}) would be dyn")
        part, part_location, nullable = _one_shape(self.schemas, node, location, depth)
        if part is node:
            found = self._own_shape(node, location, depth)
        else:
            found = self.type_of(part, part_location, depth + 1)
        return _as_nullable(found, location) if nullable else found

    def _own_shape(self, node: dict[str, Any], location: Location, depth: int) -> CelType:
        if "$ref" in node:
            if _SHAPE_KEYWORDS & (node.keys() - {"$ref"}):
                raise _not_structural(location, "a $ref beside shape keywords merges shapes")
            target = self.schemas.resolve(node["$ref"], location)
            return self.type_of(self.schemas.node(target), target, depth + 1)
        declared = node.get("type")
        types = (
            [declared] if isinstance(declared, str) else list(declared) if isinstance(declared, list) else []
        )
        nullable = "null" in types
        types = [name for name in types if name != "null"]
        if not types:
            return _untyped_values(node, location)
        if len(types) > 1:
            raise _not_structural(location, "a node of more than one JSON type is a union")
        found = self._single(types[0], node, location, depth)
        return _as_nullable(found, location) if nullable else found

    def _single(self, kind: str, node: dict[str, Any], location: Location, depth: int) -> CelType:
        if kind in _SCALARS:
            return CelType("scalar", _SCALARS[kind])
        if kind == "array":
            return self._array(node, location, depth)
        if kind == "object":
            return self._object(node, location, depth)
        raise _not_structural(location, "a JSON type with no CEL type")

    def _array(self, node: dict[str, Any], location: Location, depth: int) -> CelType:
        if "prefixItems" in node:
            raise _not_structural(location, "a tuple (prefixItems) has a shape per position")
        if "items" not in node:
            raise _not_structural(location, "an array without items would be list(dyn)")
        element = self.type_of(node["items"], location.child("items"), depth + 1)
        _check_element(element, location, "list")
        return CelType("list", element=element)

    def _object(self, node: dict[str, Any], location: Location, depth: int) -> CelType:
        extra = node.get("additionalProperties", True)
        if "patternProperties" in node:
            raise _not_structural(location, "an object with patternProperties has a shape per pattern")
        if "properties" in node or extra is False:
            if extra is not False:
                raise _not_structural(location, "an object with properties that isn't sealed")
            return CelType("message", self._message(node, location, depth).full_name)
        if not isinstance(extra, dict):
            raise _not_structural(location, "an object without properties or a value schema would be dyn")
        value = self.type_of(extra, location.child("additionalProperties"), depth + 1)
        _check_element(value, location, "map")
        return CelType("map", element=value)

    def _message(self, node: dict[str, Any], location: Location, depth: int) -> _Draft:
        draft = self.drafts.get(location)
        if draft is not None:
            return draft
        draft = _Draft(message_name(location), location)
        self.drafts[location] = draft
        required = set(node.get("required", []))
        for name, schema in node.get("properties", {}).items():
            if (location, name) in self.omitted:
                continue
            where = location.child("properties", name)
            try:
                self._check_field_name(name, where)
                draft.fields.append(
                    MessageField(name, self.type_of(schema, where, depth + 1), name in required)
                )
            except _Refusal as refusal:
                self.record(refusal)
        return draft

    def _check_field_name(self, name: str, location: Location) -> None:
        if not _IDENTIFIER.match(name):
            raise _not_structural(location, "a field name that isn't an identifier, which CEL can't select")
        if name in self.terms.reserved_words:
            raise _not_structural(location, "a field named with a CEL reserved word")


def _check_element(element: CelType, location: Location, container: Literal["list", "map"]) -> None:
    """Refuse a list item or map value that proto3 can't declare, or that ProtoJSON can't read: the activation
    parser refuses a ``null`` inside a repeated or map field, so a nullable element has no reading."""
    if element.kind in ("list", "map"):
        raise _not_structural(location, f"a {container} of {element.kind}s has no proto3 field type")
    if element.nullable:
        what = "item" if container == "list" else "value"
        raise _not_structural(
            location, f"a {container} of nullable scalars: ProtoJSON can't read a null {what} in it"
        )


def _has_shape(node: Any, location: Location, depth: int = 0) -> bool:
    """Whether ``node`` declares a shape, as opposed to only constraining values. ``true`` and ``false`` don't.
    Nested combinators are searched ``MAX_WALK_DEPTH`` deep, and deeper refuses with ``cel.limit.exceeded``."""
    if depth > MAX_WALK_DEPTH:
        reason = f"the search for a shape passes {MAX_WALK_DEPTH} nested combinators"
        raise _Refusal(LIMIT_EXCEEDED, location, reason)
    if not isinstance(node, dict):
        return False
    if _SHAPE_KEYWORDS & node.keys():
        return True
    return any(
        _has_shape(branch, location, depth + 1) for key in (*_UNIONS, "allOf") for branch in node.get(key, [])
    )


def _is_null(schemas: _Schemas, node: Any, location: Location, budget: int) -> bool:
    """Whether ``node`` is ``{"type": "null"}``, directly or at the end of a ``$ref`` chain of at most
    ``budget`` links, the walk's remaining depth. A longer chain refuses with ``cel.limit.exceeded``."""
    node, _ = _dereferenced(schemas, node, location, budget)
    return (
        isinstance(node, dict)
        and node.get("type") == "null"
        and not (_SHAPE_KEYWORDS & (node.keys() - {"type"}))
    )


def _is_string(schemas: _Schemas, node: Any, location: Location, budget: int) -> bool:
    """Whether ``node`` is a ``type: string`` that only the string keywords constrain (``_STRING_KEYWORDS``),
    directly or at the end of a ``$ref`` chain of at most ``budget`` links. Each link may hold, beside its
    ``$ref``, only those keywords without ``type``; every ``not`` subschema is held to them too. Any other
    keyword, such as ``enum``, ``const`` or an ``allOf``, refuses the branch. A longer chain refuses with
    ``cel.limit.exceeded``."""
    for _ in range(budget + 1):
        if not isinstance(node, dict):
            return False
        ref = node.get("$ref")
        if not isinstance(ref, str):
            return node.get("type") == "string" and _string_keywords_only(node, location, budget)
        if "type" in node or not _string_keywords_only(node, location, budget, _REF_KEYWORD):
            return False
        location = schemas.resolve(ref, location)
        node = schemas.node(location)
    raise _Refusal(LIMIT_EXCEEDED, location, f"the walk passes {MAX_WALK_DEPTH} nested schema nodes")


def _string_keywords_only(
    node: dict[str, Any], location: Location, budget: int, extra: frozenset[str] = frozenset()
) -> bool:
    """Whether ``node`` and each ``not`` subschema nested in it hold only ``_STRING_KEYWORDS``, annotations
    (``_ANNOTATION_KEYWORDS`` and ``x-*``) and, at the top, the ``extra`` keywords, with any ``type``
    ``string``. The ``not`` chain is followed ``budget`` deep; deeper refuses with ``cel.limit.exceeded``."""
    current: Any = node
    allowed = _STRING_KEYWORDS | _ANNOTATION_KEYWORDS | extra
    for _ in range(budget + 1):
        if not isinstance(current, dict) or current.get("type", "string") != "string":
            return False
        if not all(key in allowed or key.startswith("x-") for key in current):
            return False
        if "not" not in current:
            return True
        current, allowed = current["not"], _STRING_KEYWORDS | _ANNOTATION_KEYWORDS
    raise _Refusal(LIMIT_EXCEEDED, location, f"the walk passes {MAX_WALK_DEPTH} nested schema nodes")


def _dereferenced(schemas: _Schemas, node: Any, location: Location, budget: int) -> tuple[Any, Location]:
    """``node`` and its location at the end of its ``$ref`` chain of at most ``budget`` links: the first node
    that isn't a ``$ref`` alone. A ``$ref`` beside shape keywords ends the chain. A longer chain refuses with
    ``cel.limit.exceeded``."""
    for _ in range(budget + 1):
        if not isinstance(node, dict) or not isinstance(node.get("$ref"), str):
            return node, location
        if _SHAPE_KEYWORDS & (node.keys() - {"$ref"}):
            return node, location
        location = schemas.resolve(node["$ref"], location)
        node = schemas.node(location)
    raise _Refusal(LIMIT_EXCEEDED, location, f"the walk passes {MAX_WALK_DEPTH} nested schema nodes")


def _one_shape(
    schemas: _Schemas, node: dict[str, Any], location: Location, depth: int
) -> tuple[Any, Location, bool]:
    """The one part of ``node`` that carries its shape, its location, and whether a two-branch union with
    ``null`` makes it nullable. A union of shapes, or more than one shape-bearing part, is refused."""
    parts: list[tuple[Any, Location]] = []
    if _SHAPE_KEYWORDS & node.keys():
        parts.append((node, location))
    nullable = False
    for key in _UNIONS:
        branches = node.get(key, [])
        if not any(_has_shape(branch, location) for branch in branches):
            continue  # a oneOf or anyOf of required clauses only validates
        part, part_location, branch_nullable = _union_part(schemas, key, branches, location, depth)
        parts.append((part, part_location))
        nullable = nullable or branch_nullable
    parts += [
        (branch, location.child("allOf", str(position)))
        for position, branch in enumerate(node.get("allOf", []))
        if _has_shape(branch, location)
    ]
    if len(parts) > 1:
        what = (
            "an allOf that merges shapes" if "allOf" in node else "shape keywords beside a union merge shapes"
        )
        raise _not_structural(location, what)
    return parts[0][0], parts[0][1], nullable


def _union_part(
    schemas: _Schemas, key: str, branches: list[Any], location: Location, depth: int
) -> tuple[Any, Location, bool]:
    """The part a ``oneOf`` or ``anyOf`` with shaped branches stands for, and whether it is nullable: the other
    branch of a two-branch union with ``null``, or a plain ``string`` when every branch is a string that only
    the validator tells apart (``_is_string``). Any other union is refused."""
    budget = MAX_WALK_DEPTH - depth
    inner = _nullable_branch(schemas, branches, location.child(key), budget)
    if inner is not None:
        return branches[inner], location.child(key, str(inner)), True
    if all(
        _is_string(schemas, branch, location.child(key, str(position)), budget)
        for position, branch in enumerate(branches)
    ):
        return _STRING, location.child(key), False
    raise _not_structural(location, f"{_UNION_NAMES[key]} whose branches carry shapes is a union")


def _nullable_branch(schemas: _Schemas, branches: list[Any], location: Location, budget: int) -> int | None:
    """The position of the other branch of a two-branch union whose one branch is ``null``, or ``None``."""
    if len(branches) != 2:
        return None
    nulls = [
        position
        for position, branch in enumerate(branches)
        if _is_null(schemas, branch, location.child(str(position)), budget)
    ]
    return 1 - nulls[0] if len(nulls) == 1 else None


def _as_nullable(found: CelType, location: Location) -> CelType:
    if found.kind != "scalar":
        raise _not_structural(
            location, f"a {found.kind} or null has two readings of absence (null and empty)"
        )
    return replace(found, nullable=True)


def _untyped_values(node: dict[str, Any], location: Location) -> CelType:
    """An ``enum`` or ``const`` without ``type`` has the one JSON type its values share: ``const: 3`` and
    ``const: 3.0`` are ``int``, ``[1, 2.5]`` is ``double`` and ``const: true`` is ``bool``, as ``type: string``
    with an ``enum`` is a ``string``."""
    values = (
        node["enum"] if isinstance(node.get("enum"), list) else [node["const"]] if "const" in node else []
    )
    kinds = {_json_type(value) for value in values}
    if kinds == {"integer", "number"}:
        kinds = {"number"}  # JSON Schema's number includes its integers
    if not kinds:
        raise _not_structural(location, "an untyped node would be dyn")
    if len(kinds) > 1:
        mixed = ", ".join(sorted(kinds))
        raise _not_structural(
            location, f"an enum or const of mixed JSON types ({mixed}) has no single CEL type"
        )
    (kind,) = kinds
    if kind not in _SCALARS:
        raise _not_structural(location, f"an enum or const of {kind} values has no scalar CEL type")
    return CelType("scalar", _SCALARS[kind])


def _json_type(value: Any) -> str:
    """The JSON type of a value, with an integral number such as ``3.0`` an ``integer``, as JSON Schema reads it."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "integer" if value.is_integer() else "number"
    if isinstance(value, str):
        return "string"
    return "null" if value is None else "array" if isinstance(value, list) else "object"


def _record_name_collisions(walks: Sequence[_Walk]) -> None:
    """A refusal, through each walk's deduplication, for each message full name that two schema nodes get, in
    any scopes of the file. It is reported at the scope where the second node appears."""
    seen: dict[str, Location] = {}
    for walk in walks:
        walk.pointer = walk.scope_pointer
        for location, draft in walk.drafts.items():
            first = seen.setdefault(draft.full_name, location)
            if first != location:
                reason = f"it and {first} both type as the message {draft.full_name}"
                walk.record(_not_structural(location, reason))
