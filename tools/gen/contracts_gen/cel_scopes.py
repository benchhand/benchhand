# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rule-scope file, ``contracts/cel/scopes.yaml``, and the structural walk of each scope it declares
(ADR-0020, "Structural scopes"; spec 002 FR-001, FR-003 to FR-005, FR-014 and FR-043).

``load_scope_file`` reads the file, the only place scopes are declared, once, in this order:

1. It parses the file as YAML, with an unquoted date kept a string, and validates it against
   ``Cel.Scope.RuleScopeFile`` through ``benchhand_contracts.violations`` and the freshly published schemas.
   It then checks that each scope name and each variable name within a scope appears once, which JSON Schema
   can't express. A failure is ``cel.scope.file_invalid``, and no scope is read.
2. It resolves each variable's ``schema`` and ``pointer`` and each omitted field's ``variable`` and ``path``.
   A pointer steps only through schema positions, with RFC 6901 array indices, so one into ``examples`` or
   other data resolves to nothing. One that resolves to nothing is ``cel.scope.file_invalid``.
3. It walks every schema node a rule of the scope can reach and types it by ADR-0020's table, then checks
   each variable's declaration as its manifest will hold it (``check_declared_types``):

   ==============================================  ==================================
   JSON Schema                                     CEL
   ==============================================  ==================================
   required ``string``, ``integer``, ``number``,   ``string``, ``int``, ``double``, ``bool``
   ``boolean``
   optional scalar                                 the scalar (the field isn't required)
   scalar or ``null``                              ``wrapper(T)``, null when absent
   sealed object                                   a message
   ``additionalProperties: {schema}``              ``map(string, V)``
   array                                           ``list(T)``
   ``enum`` of strings                             ``string``; the values aren't checked
   ``enum`` or ``const`` without ``type``          the JSON type its values share: ``int`` for integral
                                                   numbers, ``double`` for any other numbers
   ``oneOf`` or ``anyOf`` whose every branch is    ``string``; the validator keeps the branch
   ``type: string`` with only ``format``,          constraints
   ``pattern``, ``minLength``, ``maxLength``,
   ``not`` and annotations
   ==============================================  ==================================

   A node with more than one shape is ``cel.scope.not_structural``, naming its schema location and the
   reason: a ``oneOf`` or ``anyOf`` whose branches carry shapes, other than a union of string branches
   that only those keywords tell apart, at each ``$ref`` link and in each ``not`` (ADR-0020, amended
   2026-12-01), an ``allOf`` (or a ``$ref`` beside shape
   keywords) that merges shapes, an untyped node, an object with properties that isn't sealed, a map of lists,
   a message, list or map or ``null``, and a field named with a CEL reserved word. proto3 has no field type for
   a list of lists, a list of maps or a map of maps, nor a field name that isn't an identifier, so those are
   refused as well. ProtoJSON, the activation parser, can't read a ``null`` inside a list or a map, so a list
   or map of nullable scalars is refused too. Validation-only keywords (``pattern``, bounds, ``if``/``then``/``else``, ``not``, a
   ``oneOf`` of ``required`` clauses and the like) carry no shape and are ignored. A ``null`` branch may be a
   ``$ref`` to ``{"type": "null"}``. No node is typed ``dyn``. A scope gets one finding per schema node and
   code, the first diagnostic, at the first variable that reached it.
4. It checks what each scope projects, after its omissions, as the ``.proto`` writer will compile it. Each
   refusal is ``cel.scope.not_structural`` at the scope's pointer:

   - contracts whose messages import each other in a cycle, naming every contract and field of the cycle. A
     message that reaches itself within one contract, such as a tree, is legal;
   - two fields of one message with the same JSON name (``proto_json_name``), such as ``foo_bar`` and
     ``fooBar`` with scalar values, naming both fields.

Message naming, which the ``.proto`` writer and the manifests rely on: a message's name follows from the
schema node it types, so one node always has one name.

- The package is ``benchhand.contracts.`` and the schema's path below ``schemas/`` without
  ``.schema.json``, with ``/`` as ``.`` and ``-`` as ``_``: ``record/bom-row.schema.json`` gives
  ``benchhand.contracts.record.bom_row``.
- The name starts with the PascalCase ``$defs`` key for a node under ``/$defs/<key>``, and with the PascalCase
  file stem otherwise (``Part``, ``BomRow``). Each pointer segment below that adds a part: a property its
  PascalCase name, ``items`` ``Item`` and ``additionalProperties`` ``Value``. A ``oneOf``, ``anyOf`` or
  ``allOf`` branch adds nothing. So ``record/part.schema.json#/properties/intent`` is
  ``benchhand.contracts.record.part.PartIntent``.
- Two nodes that get one full name, such as the properties ``foo_bar`` and ``fooBar`` of one object, are
  refused with ``cel.scope.not_structural``, across the whole file.

Stated limit: an omitted field is removed from the message of the schema node that holds it, for the whole
scope. When a second variable of the scope reaches the same node, the field is missing from its message too,
so a rule that reads it there fails the check (fail-closed).

Every finding names ``contracts/cel/scopes.yaml``, a JSON pointer into it and, for a schema node, the node's
location in its published schema. No finding quotes a value of the scope file. ``check_declared_types`` on a
written manifest names the manifest instead.

Stated limit: the scope file is authored in the repository by the project owner; hostile parser-level inputs
beyond these checks are outside the single-user threat model (003 FR-063).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.finding import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from .cel_scopes_file import _contract_findings, _duplicate_names, _file_finding, _read
from .cel_scopes_model import (
    _MANIFEST_ACTION,
    _TYPE_ACTION,
    _UNIONS,
    FILE_INVALID,
    LIMIT_EXCEEDED,
    MAX_WALK_DEPTH,
    NOT_STRUCTURAL,
    PROFILE_SCHEMA_PATH,
    PROTO_ROOT,
    SCOPE_FILE,
    SCOPE_FILE_NAME,
    SCOPE_SCHEMA_PATH,
    UNKNOWN_TYPE,
    CelType,
    Location,
    MessageField,
    MessageType,
    ScopeFile,
    ScopeFileRefused,
    TypedScope,
    TypedVariable,
)
from .cel_scopes_names import message_name, proto_json_name
from .cel_scopes_projection import _projection_findings
from .cel_scopes_schemas import _MISSING, _ProfileTerms, _Schemas
from .cel_scopes_walk import _has_shape, _is_null, _record_name_collisions, _Refusal, _Walk, _walk_finding
from .cel_scopes_walk import _untyped_values as _untyped_values
from .sources import Contract

__all__ = [
    "FILE_INVALID",
    "LIMIT_EXCEEDED",
    "MAX_WALK_DEPTH",
    "NOT_STRUCTURAL",
    "PROFILE_SCHEMA_PATH",
    "PROTO_ROOT",
    "SCOPE_FILE",
    "SCOPE_FILE_NAME",
    "SCOPE_SCHEMA_PATH",
    "UNKNOWN_TYPE",
    "CelType",
    "Location",
    "MessageField",
    "MessageType",
    "ScopeFile",
    "ScopeFileRefused",
    "TypedScope",
    "TypedVariable",
    "check_declared_types",
    "declared_variables",
    "load_scope_file",
    "message_name",
    "proto_json_name",
]


def load_scope_file(path: Path, contracts: Sequence[Contract]) -> ScopeFile:
    """The scope file at ``path``, read once: its profile settings, every scope, typed against the published
    schemas in ``contracts``, and every scope's declaration. The profile and the declarations are the ones the
    contract check accepted, from the same read.

    Raise ``ScopeFileRefused`` with every finding when the file fails its contract (then no scope is read),
    or when any scope doesn't resolve or isn't structural."""
    schemas = _Schemas(contracts)
    document = _read(path)
    invalid = _contract_findings(document, schemas) or _duplicate_names(document)
    if invalid:
        raise ScopeFileRefused(invalid)
    typed: list[tuple[int, _Walk]] = []
    findings: list[Finding] = []
    for index, scope in enumerate(document["scopes"]):
        walk, resolve_findings = _type_scope(scope, index, schemas)
        findings += resolve_findings
        if walk is not None:
            typed.append((index, walk))
    _record_name_collisions([walk for _, walk in typed])
    scopes: list[TypedScope] = []
    for index, walk in typed:
        findings += walk.findings
        if not walk.findings:
            scope = walk.typed_scope(document["scopes"][index])
            findings += _scope_file_type_findings(scope, index, schemas)
            findings += _projection_findings(scope, index)
            scopes.append(scope)
    if findings:
        raise ScopeFileRefused(findings)
    return ScopeFile(document["profile"], tuple(scopes), tuple(document["scopes"]))


def declared_variables(scope: TypedScope) -> list[dict[str, str]]:
    """The ``variables`` of ``scope``'s manifest: each name with its CEL type, a primitive or a message's full
    name. A variable whose node types as a list, a map or a nullable scalar gets that type's CEL name, which
    a manifest can't declare, so ``check_declared_types`` refuses it."""
    return [{"name": variable.name, "type": variable.type.cel_name} for variable in scope.variables]


def check_declared_types(
    scope: TypedScope,
    variables: Sequence[Mapping[str, Any]],
    contracts: Sequence[Contract],
    manifest_path: str,
) -> list[Finding]:
    """``cel.profile.unknown_type`` for each of a manifest's ``variables`` whose type is neither a CEL primitive
    nor a message of ``scope``. The profile schema checks only a message name's form (``Cel.Profile``)."""
    terms = _ProfileTerms(_Schemas(contracts))
    return [
        _unknown_type(
            _unknown_type_message(index, variable, scope, terms),
            manifest_path,
            f"/variables/{index}/type",
            _MANIFEST_ACTION,
        )
        for index in _unknown_types(scope, variables, terms)
        for variable in (variables[index],)
    ]


def _scope_file_type_findings(scope: TypedScope, scope_index: int, schemas: _Schemas) -> list[Finding]:
    """``check_declared_types`` over the declarations the scope's manifest will hold, reported at each
    variable's pointer in the scope file, since no manifest is written for a refused scope."""
    terms = _ProfileTerms(schemas)
    variables = declared_variables(scope)
    return [
        _unknown_type(
            _unknown_type_message(index, variables[index], scope, terms),
            SCOPE_FILE,
            f"/scopes/{scope_index}/variables/{index}/pointer",
            _TYPE_ACTION,
        )
        for index in _unknown_types(scope, variables, terms)
    ]


def _unknown_types(
    scope: TypedScope, variables: Sequence[Mapping[str, Any]], terms: _ProfileTerms
) -> list[int]:
    known = scope.message_names()
    return [
        index
        for index, variable in enumerate(variables)
        if variable.get("type") not in terms.primitive_types and variable.get("type") not in known
    ]


def _unknown_type_message(
    index: int, variable: Mapping[str, Any], scope: TypedScope, terms: _ProfileTerms
) -> str:
    name, declared = variable.get("name"), variable.get("type")
    who = f"variable {name}" if terms.is_variable_name(name) else f"the variable at /variables/{index}"
    what = f"type {declared}" if terms.is_message_name(declared) else "its type"
    return f"{who}: {what} is neither a CEL primitive nor a message of the {scope.name} descriptor set"


def _unknown_type(message: str, path: str, pointer: str, action: str) -> Finding:
    return Finding(
        code=UNKNOWN_TYPE, severity=Severity.error, path=path, pointer=pointer, message=message, action=action
    )


def _type_scope(scope: dict[str, Any], index: int, schemas: _Schemas) -> tuple[_Walk | None, list[Finding]]:
    """The scope's walk, whose ``findings`` hold its refusals, or ``None`` and the findings of a variable or an
    omitted field that doesn't resolve."""
    base = f"/scopes/{index}"
    roots, findings = _resolve_variables(scope, base, schemas)
    omitted, omit_findings = _resolve_omissions(scope, base, roots, schemas)
    findings += omit_findings
    if findings:
        return None, findings
    walk = _Walk(schemas, _ProfileTerms(schemas), omitted, base)
    for position, variable in enumerate(scope["variables"]):
        walk.variable(variable["name"], roots[variable["name"]], f"{base}/variables/{position}")
    return walk, []


def _resolve_variables(
    scope: dict[str, Any], base: str, schemas: _Schemas
) -> tuple[dict[str, Location], list[Finding]]:
    roots: dict[str, Location] = {}
    findings = []
    for position, variable in enumerate(scope["variables"]):
        pointer = f"{base}/variables/{position}"
        contract = schemas.by_id.get(variable["schema"])
        if contract is None:
            findings.append(_file_finding(f"{pointer}/schema", "names no published schema"))
            continue
        location = Location(contract.rel_path, variable["pointer"])
        if schemas.node(location) is _MISSING:
            findings.append(
                _file_finding(f"{pointer}/pointer", f"resolves to no schema in {contract.rel_path}")
            )
            continue
        roots[variable["name"]] = location
    return roots, findings


def _resolve_omissions(
    scope: dict[str, Any], base: str, roots: Mapping[str, Location], schemas: _Schemas
) -> tuple[frozenset[tuple[Location, str]], list[Finding]]:
    """Each omitted field as the location of the object node that holds it and the field's name."""
    omitted: set[tuple[Location, str]] = set()
    findings = []
    names = {variable["name"] for variable in scope["variables"]}
    for position, entry in enumerate(scope["omit"]):
        pointer = f"{base}/omit/{position}"
        if entry["variable"] not in names:
            findings.append(_file_finding(f"{pointer}/variable", "names no variable of the scope"))
            continue
        root = roots.get(entry["variable"])
        if root is None:
            continue  # the variable itself was refused
        try:
            target = _field_location(schemas, root, entry["path"].split("."))
        except _Refusal as refusal:
            findings.append(_walk_finding(refusal, f"{pointer}/path"))
            continue
        if target is None:
            findings.append(_file_finding(f"{pointer}/path", "names no field below its variable"))
            continue
        omitted.add(target)
    return frozenset(omitted), findings


def _field_location(schemas: _Schemas, root: Location, path: list[str]) -> tuple[Location, str] | None:
    node, location = schemas.node(root), root
    for depth, segment in enumerate(path):
        holder = _object_holding(schemas, node, location)
        if holder is None or segment not in holder[0].get("properties", {}):
            return None
        if depth == len(path) - 1:
            return holder[1], segment
        node, location = holder[0]["properties"][segment], holder[1].child("properties", segment)
    return None


def _object_holding(
    schemas: _Schemas, node: Any, location: Location
) -> tuple[dict[str, Any], Location] | None:
    """The object node with ``properties`` that ``node`` stands for, through ``$ref``s, a list's items, a map's
    values and the one shape-bearing branch of a combinator, at the location the walk types it."""
    for step in range(MAX_WALK_DEPTH):
        if not isinstance(node, dict):
            return None
        if isinstance(node.get("properties"), dict):
            return node, location
        inward = _inward(schemas, node, location, MAX_WALK_DEPTH - step)
        if inward is None:
            return None
        node, location = inward
    return None


def _inward(
    schemas: _Schemas, node: dict[str, Any], location: Location, budget: int
) -> tuple[Any, Location] | None:
    if isinstance(node.get("$ref"), str):
        target = schemas.resolve(node["$ref"], location)
        return schemas.node(target), target
    for key in ("items", "additionalProperties"):
        if isinstance(node.get(key), dict):
            return node[key], location.child(key)
    branches = [
        (branch, location.child(key, str(position)))
        for key in (*_UNIONS, "allOf")
        for position, branch in enumerate(node.get(key, []))
        if _has_shape(branch, location) and not _is_null(schemas, branch, location, budget)
    ]
    return branches[0] if len(branches) == 1 else None
