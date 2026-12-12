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

import json
import posixpath
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

import yaml
from benchhand_contracts.finding import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.validation import I_JSON_RULE, ContractViolation, violations

from .examples import contract_registry
from .sources import CONTRACTS_DIR, SCHEMA_SUFFIX, Contract

SCOPE_FILE_NAME = "cel/scopes.yaml"
"""The scope file's path below ``contracts/``."""
SCOPE_FILE = f"{CONTRACTS_DIR}/{SCOPE_FILE_NAME}"
SCOPE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/cel/scope.schema.json"
PROFILE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/cel/profile.schema.json"
PROTO_ROOT = "benchhand.contracts"

# A fixed bound, not a setting.
MAX_WALK_DEPTH = 64
"""How many schema nodes deep the walk follows one chain of fields, ``$ref``s and combinators, and how deep it
looks into nested combinators for a shape, before it refuses with ``cel.limit.exceeded``. A message is walked
once, so a recursive contract stays well inside it."""

FILE_INVALID = "cel.scope.file_invalid"
NOT_STRUCTURAL = "cel.scope.not_structural"
LIMIT_EXCEEDED = "cel.limit.exceeded"
UNKNOWN_TYPE = "cel.profile.unknown_type"

_FILE_ACTION = (
    f"Correct {SCOPE_FILE} against Cel.Scope.RuleScopeFile (docs/contract/cel.md), then run `just contracts`."
)
_WALK_ACTION = (
    "List the field in the scope's omit entries, or make the contract structural (ADR-0020, "
    "Structural scopes), then run `just contracts`."
)
_TYPE_ACTION = (
    f"Point the variable at a scalar or a sealed object in {SCOPE_FILE}, then run `just contracts`; "
    "a manifest declares only a CEL primitive or a message."
)
_MANIFEST_ACTION = "Regenerate the manifest with `just contracts`; only the generator writes it."

_SCALARS = {"string": "string", "integer": "int", "number": "double", "boolean": "bool"}
_SHAPE_KEYWORDS = frozenset(
    {"type", "properties", "patternProperties", "additionalProperties", "items", "prefixItems", "$ref"}
    | {"enum", "const"}
)
_UNIONS = ("oneOf", "anyOf")
_UNION_NAMES = {"oneOf": "a oneOf", "anyOf": "an anyOf"}
_STRING: Mapping[str, str] = {"type": "string"}
"""The part a union of string branches stands for (``_union_part``). Read only."""
_STRING_KEYWORDS = frozenset({"type", "format", "pattern", "minLength", "maxLength", "not"})
"""The keywords a branch of a union of strings may hold (ADR-0020, amended 2026-12-01), besides annotations."""
_ANNOTATION_KEYWORDS = frozenset({"description", "title", "$comment", "examples"})
"""Keywords that constrain nothing. An ``x-`` extension keyword is an annotation too."""
_REF_KEYWORD = frozenset({"$ref"})
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The positions of a JSON Schema 2020-12 document that hold a schema, by how a pointer steps into them.
_SCHEMA_KEYWORDS = frozenset(
    {"items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames"}
    | {"unevaluatedItems", "unevaluatedProperties"}
)
_SCHEMA_MAP_KEYWORDS = frozenset({"properties", "$defs", "patternProperties", "dependentSchemas"})
_SCHEMA_LIST_KEYWORDS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_ARRAY_INDEX = re.compile("0|[1-9][0-9]*")
"""An RFC 6901 array index: ASCII digits, without a leading zero. Used with ``fullmatch``."""


# --- typed results -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Location:
    """A node of a published schema: its path below ``schemas/`` and a JSON pointer into it."""

    rel_path: str
    pointer: str

    def child(self, *tokens: str) -> Location:
        return Location(self.rel_path, self.pointer + "".join(f"/{_escape(token)}" for token in tokens))

    def __str__(self) -> str:
        return f"{self.rel_path}#{self.pointer}"


@dataclass(frozen=True)
class CelType:
    """The CEL type of a schema node. ``name`` is the scalar's CEL name or the message's full name;
    ``element`` is a list's item or a map's value type."""

    kind: Literal["scalar", "message", "list", "map"]
    name: str = ""
    element: CelType | None = None
    nullable: bool = False

    @property
    def cel_name(self) -> str:
        """The type as CEL writes it, such as ``int``, ``wrapper(string)`` or ``map(string, list(int))``."""
        if self.kind == "list" and self.element is not None:
            return f"list({self.element.cel_name})"
        if self.kind == "map" and self.element is not None:
            return f"map(string, {self.element.cel_name})"
        return f"wrapper({self.name})" if self.nullable else self.name


@dataclass(frozen=True)
class MessageField:
    name: str
    type: CelType
    required: bool


@dataclass(frozen=True)
class MessageType:
    """The message that types one sealed object node, without the fields its scope omits."""

    full_name: str
    source: Location
    fields: tuple[MessageField, ...]


@dataclass(frozen=True)
class TypedVariable:
    name: str
    type: CelType


@dataclass(frozen=True)
class TypedScope:
    """One structural scope: its variables' types and every message they reach, ordered by full name."""

    name: str
    variables: tuple[TypedVariable, ...]
    messages: tuple[MessageType, ...]

    def message_names(self) -> frozenset[str]:
        return frozenset(message.full_name for message in self.messages)


class ScopeFileRefused(Exception):
    """The scope file, or a scope it declares, is refused. ``findings`` holds every reason."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        self.findings = tuple(findings)
        lines = [f"{f.code} {f.path}#{f.pointer or ''}: {f.message}" for f in self.findings]
        super().__init__(f"{SCOPE_FILE} is refused:\n" + "\n".join(f"  {line}" for line in lines))


# --- the entry point ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeFile:
    """The scope file as one validated read: its ``profile`` (the extensions, options, checkers of record and
    container every scope's manifest shares), its typed scopes, in the file's order, and each scope's
    ``Cel.Scope.ScopeDeclaration`` as the file holds it, in the same order."""

    profile: dict[str, Any]
    scopes: tuple[TypedScope, ...]
    declarations: tuple[dict[str, Any], ...]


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


# --- the published schemas --------------------------------------------------------------------------------


_MISSING = object()


class _Schemas:
    """The published schemas by ``$id`` and by path, and node lookup with relative ``$ref``s."""

    def __init__(self, contracts: Sequence[Contract]) -> None:
        self.by_id = {contract.schema_id: contract for contract in contracts}
        self.by_path = {contract.rel_path: contract for contract in contracts}
        self.registry = contract_registry(list(contracts))

    def node(self, location: Location) -> Any:
        """The schema at ``location``, or ``_MISSING`` when the pointer leaves the schema positions of the
        document, such as into ``examples``, or names nothing."""
        contract = self.by_path.get(location.rel_path)
        if contract is None:
            return _MISSING
        current: Any = contract.schema
        tokens = _tokens(location.pointer)
        position = 0
        while position < len(tokens) and current is not _MISSING:
            current, position = _schema_child(current, tokens, position)
        return current if isinstance(current, dict | bool) else _MISSING

    def resolve(self, ref: str, base: Location) -> Location:
        target, _, fragment = ref.partition("#")
        rel_path = (
            posixpath.normpath(posixpath.join(posixpath.dirname(base.rel_path), target)) if target else ""
        )
        return Location(rel_path or base.rel_path, unquote(fragment))

    def schema(self, schema_id: str) -> dict[str, Any]:
        return self.by_id[schema_id].schema


def _schema_child(node: Any, tokens: list[str], position: int) -> tuple[Any, int]:
    """The schema that ``tokens[position:]`` steps into from the schema ``node``, and the position after the
    tokens it used: one for a keyword that holds a schema, two for a keyword that holds a map or a list of them.
    Anything else is ``_MISSING``."""
    if not isinstance(node, dict):
        return _MISSING, position
    keyword = tokens[position]
    value = node.get(keyword, _MISSING)
    if keyword in _SCHEMA_KEYWORDS:
        return value, position + 1
    if position + 1 == len(tokens):
        return _MISSING, position
    key = tokens[position + 1]
    if keyword in _SCHEMA_MAP_KEYWORDS and isinstance(value, dict):
        return value.get(key, _MISSING), position + 2
    if keyword in _SCHEMA_LIST_KEYWORDS and isinstance(value, list) and _ARRAY_INDEX.fullmatch(key):
        if len(key) > len(str(len(value))):  # past the end, and int() of a long token can raise
            return _MISSING, position + 2
        index = int(key)
        return (value[index] if index < len(value) else _MISSING), position + 2
    return _MISSING, position


def _tokens(pointer: str) -> list[str]:
    return [_unescape(token) for token in pointer.split("/")[1:]]


def _escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _unescape(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


class _ProfileTerms:
    """What ``Cel.Profile`` says about names: the CEL primitive types, the variable-name and message-name
    patterns, and CEL's reserved words (the ``not`` of ``VariableName``)."""

    def __init__(self, schemas: _Schemas) -> None:
        defs = schemas.schema(PROFILE_SCHEMA_ID)["$defs"]
        self.primitive_types = frozenset(defs["PrimitiveType"]["enum"])
        self.reserved_words = frozenset(
            word for clause in defs["VariableName"]["not"]["anyOf"] for word in clause.get("enum", [])
        )
        self._variable = re.compile(defs["VariableName"]["pattern"])
        self._message = re.compile(defs["MessageTypeName"]["pattern"])

    def is_variable_name(self, value: Any) -> bool:
        return (
            isinstance(value, str) and bool(self._variable.match(value)) and value not in self.reserved_words
        )

    def is_message_name(self, value: Any) -> bool:
        return isinstance(value, str) and bool(self._message.match(value))


# --- step 1: the file and its contract ---------------------------------------------------------------------


def _file_finding(pointer: str, message: str, line: int | None = None, column: int | None = None) -> Finding:
    if line is not None and column is not None:
        return Finding(
            code=FILE_INVALID,
            severity=Severity.error,
            path=SCOPE_FILE,
            line=line,
            column=column,
            message=message,
            action=_FILE_ACTION,
        )
    return Finding(
        code=FILE_INVALID,
        severity=Severity.error,
        path=SCOPE_FILE,
        pointer=pointer,
        message=message,
        action=_FILE_ACTION,
    )


class _ScopeFileLoader(yaml.SafeLoader):
    """``SafeLoader`` without the implicit timestamp, so an unquoted date such as ``2026-02-31`` stays a string
    for the contract to judge, instead of a date that PyYAML builds or fails to build."""


_ScopeFileLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _read(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ScopeFileRefused(
            [_file_finding("", "there is no scope file; every scope is declared in it")]
        ) from None
    except (OSError, UnicodeDecodeError) as error:
        message = f"the scope file can't be read as UTF-8 text ({type(error).__name__})"
        raise ScopeFileRefused([_file_finding("", message)]) from None
    loader: _ScopeFileLoader | None = None
    try:
        loader = _ScopeFileLoader(text)  # PyYAML's reader checks the characters here, so this is guarded too
        document = loader.get_single_data()
    except yaml.MarkedYAMLError as error:
        mark = error.problem_mark
        if mark is None:
            raise ScopeFileRefused([_file_finding("", "the scope file isn't valid YAML")]) from None
        line, column = mark.line + 1, mark.column + 1
        message = f"the scope file isn't valid YAML at line {line} column {column}"
        raise ScopeFileRefused([_file_finding("", message, line, column)]) from None
    except Exception:  # Any other parser failure, such as an explicit !!timestamp PyYAML can't build.
        raise ScopeFileRefused([_file_finding("", "the scope file can't be parsed as YAML")]) from None
    finally:
        if loader is not None:
            loader.dispose()
    return _as_json(document)


def _as_json(document: Any) -> Any:
    """``document`` as JSON data: a copy of its mappings, lists, strings, numbers, booleans and nulls. A value
    JSON can't hold, such as a date, binary data or a set built from an explicit tag, refuses the file."""
    try:
        return json.loads(json.dumps(document))
    except (TypeError, ValueError, RecursionError):
        message = "the scope file holds a YAML value that JSON data can't hold"
        raise ScopeFileRefused([_file_finding("", message)]) from None


def _contract_findings(document: Any, schemas: _Schemas) -> list[Finding]:
    """The scope file judged by the shared validator against the freshly published schemas, so the NaN and
    I-JSON boundary and the pointer are the same as at every other contract boundary."""
    found = violations(SCOPE_SCHEMA_ID, document, registry=schemas.registry)
    return [_file_finding(violation.pointer, _contract_message(violation)) for violation in found]


def _contract_message(violation: ContractViolation) -> str:
    """Names the broken rule, and for ``required`` the missing property, which the contract declares. The
    validator's own message isn't used: it may quote the value."""
    where = "the scope file" if not violation.pointer else "this value"
    if violation.missing is not None:
        return f"{where} lacks the required property {violation.missing}"
    if violation.message == I_JSON_RULE:
        return f"{where} holds a value that isn't I-JSON (RFC 7493), such as a lone surrogate or a cycle"
    if not violation.schema_path:
        return f"{where} holds NaN or Infinity, which isn't a JSON number"
    keyword = violation.schema_path.rsplit("/", 1)[-1]
    return f"{where} breaks the `{keyword}` rule of Cel.Scope.RuleScopeFile"


def _duplicate_names(document: dict[str, Any]) -> list[Finding]:
    scopes = document["scopes"]
    findings = _duplicates([scope["name"] for scope in scopes], "/scopes", "scope")
    for index, scope in enumerate(scopes):
        base = f"/scopes/{index}/variables"
        findings += _duplicates([variable["name"] for variable in scope["variables"]], base, "variable")
    return findings


def _duplicates(names: list[str], base: str, what: str) -> list[Finding]:
    first: dict[str, int] = {}
    findings = []
    for index, name in enumerate(names):
        if name in first:
            message = f"this {what} repeats the name of {base}/{first[name]}; each {what} name appears once"
            findings.append(_file_finding(f"{base}/{index}/name", message))
        else:
            first[name] = index
    return findings


# --- step 2: variables and omitted fields ------------------------------------------------------------------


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


# --- step 3: the structural walk ---------------------------------------------------------------------------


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


# --- message names -----------------------------------------------------------------------------------------


def message_name(location: Location) -> str:
    """The full name of the message that types the object node at ``location`` (module docstring)."""
    package = location.rel_path.removesuffix(SCHEMA_SUFFIX).replace("/", ".").replace("-", "_")
    tokens = _tokens(location.pointer)
    if len(tokens) >= 2 and tokens[0] == "$defs":
        name, rest = _pascal(tokens[1]), tokens[2:]
    else:
        name, rest = _pascal(posixpath.basename(location.rel_path).removesuffix(SCHEMA_SUFFIX)), tokens
    return f"{PROTO_ROOT}.{package}.{name}{''.join(_name_parts(rest))}"


def _name_parts(tokens: list[str]) -> Iterator[str]:
    position = 0
    while position < len(tokens):
        token = tokens[position]
        if token in ("properties", "$defs") and position + 1 < len(tokens):
            yield _pascal(tokens[position + 1])
            position += 2
        elif token in (*_UNIONS, "allOf"):
            position += 2
        else:
            yield {"items": "Item", "additionalProperties": "Value"}.get(token, _pascal(token))
            position += 1


def _pascal(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[_\-.]", name) if part)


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


# --- the projection: imports between contracts and JSON names -------------------------------------------------


def _projection_findings(scope: TypedScope, index: int) -> list[Finding]:
    """The refusals of what ``scope`` projects after its omissions, which ``buf`` would otherwise refuse without
    naming the scope: a cycle of imports between contracts, and two fields of a message with one JSON name.
    A message that reaches itself within one contract is legal: proto3 resolves it within the file."""
    pointer = f"/scopes/{index}"
    refusals = [*_import_cycle_refusals(scope), *_json_name_refusals(scope)]
    return [_walk_finding(refusal, pointer) for refusal in refusals]


def _import_edges(scope: TypedScope) -> dict[str, dict[str, Location]]:
    """For each contract of ``scope``, the other contracts its messages' fields reach, each with the first
    field that does, in message and field order."""
    by_name = {message.full_name: message for message in scope.messages}
    edges: dict[str, dict[str, Location]] = {}
    for message in scope.messages:
        source = message.source.rel_path
        targets = edges.setdefault(source, {})
        for field_ in message.fields:
            leaf = field_.type.element or field_.type
            target = by_name[leaf.name].source.rel_path if leaf.kind == "message" else source
            if target != source:
                targets.setdefault(target, message.source.child("properties", field_.name))
    return edges


def _import_cycle_refusals(scope: TypedScope) -> list[_Refusal]:
    """One refusal per cycle of imports, at the field of its first import, naming every contract and field of
    the cycle. The cycles are found by iteration: each found cycle's contracts leave the graph."""
    edges = _import_edges(scope)
    graph = {source: set(targets) for source, targets in edges.items()}
    refusals = []
    for _ in range(len(graph)):
        graph = _on_cycles(graph)
        if not graph:
            break
        cycle = _one_cycle(graph)
        fields = [edges[source][target] for source, target in zip(cycle, [*cycle[1:], cycle[0]], strict=True)]
        chain = " -> ".join([*cycle, cycle[0]])
        others = ", ".join(str(location) for location in fields[1:])
        reason = f"the contracts import each other in a cycle ({chain}), through this field and {others}"
        refusals.append(_not_structural(fields[0], reason))
        graph = {node: targets - set(cycle) for node, targets in graph.items() if node not in cycle}
    return refusals


def _on_cycles(graph: Mapping[str, set[str]]) -> dict[str, set[str]]:
    """``graph`` without, until none is left, each node that no edge enters or leaves. Each node left has an
    edge to another node left, so a walk along the edges comes back to a node it has passed."""
    nodes = set(graph)
    for _ in range(len(graph) + 1):
        incoming = {target for node in nodes for target in graph[node] if target in nodes}
        kept = {node for node in nodes if node in incoming and graph[node] & nodes}
        if kept == nodes:
            break
        nodes = kept
    return {node: graph[node] & nodes for node in sorted(nodes)}


def _one_cycle(graph: Mapping[str, set[str]]) -> list[str]:
    """A cycle of ``graph``, which ``_on_cycles`` left: the walk from its first node along each node's first
    edge, from the node it reaches twice."""
    node = min(graph)
    path: list[str] = []
    seen: dict[str, int] = {}
    while node not in seen:
        seen[node] = len(path)
        path.append(node)
        node = min(graph[node])
    return path[seen[node] :]


def _json_name_refusals(scope: TypedScope) -> list[_Refusal]:
    refusals = []
    for message in scope.messages:
        first: dict[str, str] = {}
        for field_ in message.fields:
            json_name = proto_json_name(field_.name)
            other = first.setdefault(json_name, field_.name)
            if other != field_.name:
                where = message.source.child("properties", field_.name)
                reason = (
                    f"it and {message.source.child('properties', other)} have the same JSON name "
                    f"{json_name}, which proto3 refuses in one message"
                )
                refusals.append(_not_structural(where, reason))
    return refusals


def proto_json_name(name: str) -> str:
    """The JSON name protoc gives a field: without its underscores, each letter after one in upper case
    (``foo_bar`` and ``foo__bar`` are ``fooBar``, ``_foo`` is ``Foo``)."""
    parts: list[str] = []
    upper = False
    for character in name:
        if character == "_":
            upper = True
        else:
            parts.append(character.upper() if upper else character)
            upper = False
    return "".join(parts)
