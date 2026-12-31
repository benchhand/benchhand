# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The activation of one evaluation, validated and read as the scope's typed messages (spec 002, FR-027 and
FR-051; research R13; ADR-0020, "Presence semantics").

``typed_activation`` works in this order, and no rule runs before it returns:

1. The scope's declaration (``Cel.Scope.ScopeDeclaration``, which ``CelHost`` reads from the package) has been
   checked
   against the loaded profile (``declaration.declaration_refusals``), and the activation must hold every variable
   it declares that the activation's schema object requires, and no variable it doesn't declare. A declared
   variable the schema object doesn't require, such as ``GateActivation``'s ``version``, may be absent: it is left
   unbound, so a rule that reads it fails its evaluation (``cel.eval.unknown``, FR-028) and never passes.
2. Each variable's whole value is validated against the schema node its ``ScopeVariable`` names: the published
   schema's ``$id`` with ``pointer`` as its fragment, through ``benchhand_contracts.validation.violations``. The
   project files the activation is built from were checked against their contracts when they were loaded (spec
   001, FR-007), so this checks the activation itself, a forbidden ``null`` or a builder fault included.
3. Each number is checked against the field that will hold it: an integer outside the range of its ``int64``
   field, or one that a ``double`` field can only round, gives ``cel.activation.unrepresentable`` (FR-051).
4. Only then is each value read as its typed message with ``json_format.ParseDict`` and unknown fields ignored.
   The scope's message holds only the fields the scope keeps, so this is the projection that drops each
   ``OmittedField`` path, and it can drop nothing that step 2 hasn't validated.

A refusal raises ``EvalRefused``. Its findings name the scope, the variable and a path inside it, never a value.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from benchhand_contracts.models.cel.profile_schema import PrimitiveType
from benchhand_contracts.models.cel.scope_schema import ScopeDeclaration, ScopeVariable
from benchhand_contracts.validation import UnknownSchemaError, schema_at, violations
from google.protobuf import json_format, message_factory
from google.protobuf.descriptor import Descriptor, FieldDescriptor
from google.protobuf.message import Message

from benchhand_core.cel.findings import ACTIVATION_INVALID, ACTIVATION_UNREPRESENTABLE, eval_finding
from benchhand_core.cel.profile import EnvironmentProfile
from benchhand_core.record.finding import Finding

UNDECLARED_VARIABLE = "the activation holds a variable the scope doesn't declare"

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1
UINT64_MAX = 2**64 - 1

_INT64 = "int64"
_UINT64 = "uint64"
_DOUBLE = "double"
_WRAPPER_KINDS = {
    "google.protobuf.Int64Value": _INT64,
    "google.protobuf.UInt64Value": _UINT64,
    "google.protobuf.DoubleValue": _DOUBLE,
}
_FIELD_KINDS = {
    FieldDescriptor.TYPE_INT64: _INT64,
    FieldDescriptor.TYPE_UINT64: _UINT64,
    FieldDescriptor.TYPE_DOUBLE: _DOUBLE,
}
_PRIMITIVE_KINDS = {PrimitiveType.int: _INT64, PrimitiveType.uint: _UINT64, PrimitiveType.double: _DOUBLE}


class EvalRefused(ValueError):
    """An evaluation refused before its program runs: each finding is ``cel.activation.invalid`` or
    ``cel.activation.unrepresentable``."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        self.findings = tuple(findings)
        super().__init__("; ".join(finding.message for finding in self.findings))


def typed_activation(
    scope: str,
    manifest: EnvironmentProfile,
    pool_message: Mapping[str, Descriptor],
    declaration: ScopeDeclaration,
    activation: Mapping[str, object],
) -> dict[str, object]:
    """The activation the engine reads: each variable of ``activation`` as its typed message, or as a plain value
    for a primitive type. ``declaration`` has passed ``declaration.declaration_refusals`` against ``manifest``.
    ``pool_message`` gives the descriptor of each message-typed variable. Raises ``EvalRefused`` in the order the
    module describes."""
    refusals = _variable_refusals(scope, declaration, activation)
    if refusals:
        raise EvalRefused(refusals)
    present = [variable for variable in declaration.variables if variable.name in activation]
    for variable in present:
        refusal = _schema_refusal(scope, variable, activation[variable.name])
        if refusal is not None:
            refusals.append(refusal)
    if refusals:
        raise EvalRefused(refusals)
    types = {variable.name: variable.type for variable in manifest.variables}
    for variable in present:
        refusal = _number_refusal(scope, variable.name, types[variable.name], pool_message, activation)
        if refusal is not None:
            refusals.append(refusal)
    if refusals:
        raise EvalRefused(refusals)
    return {
        variable.name: _typed_value(scope, variable.name, types[variable.name], pool_message, activation)
        for variable in present
    }


def _variable_refusals(
    scope: str, declaration: ScopeDeclaration, activation: Mapping[str, object]
) -> list[Finding]:
    declared = [variable.name for variable in declaration.variables]
    found = [
        eval_finding(ACTIVATION_INVALID, scope, f"the activation has no variable {variable.name}")
        for variable in declaration.variables
        if variable.name not in activation and _required(variable)
    ]
    if any(not isinstance(name, str) or name not in declared for name in activation):
        found.append(eval_finding(ACTIVATION_INVALID, scope, UNDECLARED_VARIABLE))
    return found


def _required(variable: ScopeVariable) -> bool:
    """Whether the activation must hold ``variable``: true unless its pointer names a property of an object
    schema whose ``required`` list leaves it out. A pointer of another form, or an object that can't be read,
    counts as required (fail closed)."""
    suffix = f"/properties/{variable.name}"
    if not variable.pointer.endswith(suffix):
        return True
    try:
        parent = schema_at(f"{variable.schema_}#{variable.pointer[: -len(suffix)]}")
    except UnknownSchemaError:
        return True
    if not isinstance(parent, dict) or variable.name not in parent.get("properties", {}):
        return True
    required = parent.get("required", [])
    return not isinstance(required, list) or variable.name in required


def _schema_refusal(scope: str, variable: ScopeVariable, value: object) -> Finding | None:
    schema_id = variable.schema_ + (f"#{variable.pointer}" if variable.pointer else "")
    try:
        found = violations(schema_id, value)
    except Exception:  # the declaration resolved; a value the validator can't read refuses with fixed text
        message = f"variable {variable.name} can't be validated against its schema node"
        return eval_finding(ACTIVATION_INVALID, scope, message)
    if not found:
        return None
    first = found[0]
    message = f"variable {variable.name} breaks its schema at {first.pointer or '/'}"
    if first.missing is not None:
        message += f": it lacks {first.missing}"
    return eval_finding(ACTIVATION_INVALID, scope, message)


# --- the numeric boundary (FR-051) ---------------------------------------------------------------------------


def _number_refusal(
    scope: str,
    name: str,
    type_name: PrimitiveType | str,
    pool_message: Mapping[str, Descriptor],
    activation: Mapping[str, object],
) -> Finding | None:
    value = activation[name]
    if isinstance(type_name, PrimitiveType):
        kind = _PRIMITIVE_KINDS.get(type_name)
        if kind is None or _holds(kind, value):
            return None
        message = f"variable {name} holds a number its type {type_name.value} can't hold"
        return eval_finding(ACTIVATION_UNREPRESENTABLE, scope, message)
    path = unrepresentable_path(pool_message[name], value)
    if path is None:
        return None
    message = f"variable {name}, field {path}, holds a number its field can't hold without rounding"
    return eval_finding(ACTIVATION_UNREPRESENTABLE, scope, message)


def unrepresentable_path(descriptor: Descriptor, value: object) -> str | None:
    """The dotted path, below a value of message ``descriptor``, of the first number its field can't hold: a list
    index is a number and a map key is ``*``. None when every number fits. A member the message has no field for
    is skipped, as ``ParseDict`` ignores it."""
    pending: list[tuple[Descriptor, object, str]] = [(descriptor, value, "")]
    while pending:
        message, member, path = pending.pop()
        if not isinstance(member, Mapping):
            continue
        for field in message.fields:
            if field.name in member:
                found = _check_field(field, member[field.name], path, pending)
                if found is not None:
                    return found
    return None


def _check_field(
    field: FieldDescriptor, value: object, path: str, pending: list[tuple[Descriptor, object, str]]
) -> str | None:
    """The path of the first item of ``field`` that its number kind can't hold. Items of a message type are queued
    on ``pending`` for ``unrepresentable_path`` to walk."""
    value_field, items = _field_items(field, value, path)
    kind = _number_kind(value_field)
    for item_path, item in items:
        if kind is not None and not _holds(kind, item):
            return item_path
        if kind is None and value_field.message_type is not None:
            pending.append((value_field.message_type, item, item_path))
    return None


def _field_items(
    field: FieldDescriptor, value: object, path: str
) -> tuple[FieldDescriptor, list[tuple[str, object]]]:
    """The field that types each item of ``value``, and each item with its path."""
    base = f"{path}.{field.name}" if path else field.name
    entry = field.message_type
    if entry is not None and entry.GetOptions().map_entry:
        items = list(value.values()) if isinstance(value, Mapping) else []
        return entry.fields_by_name["value"], [(f"{base}.*", item) for item in items]
    if field.is_repeated:
        items = list(value) if isinstance(value, list) else []
        return field, [(f"{base}.{index}", item) for index, item in enumerate(items)]
    return field, [(base, value)]


def _number_kind(field: FieldDescriptor) -> str | None:
    if field.message_type is not None:
        return _WRAPPER_KINDS.get(field.message_type.full_name)
    return _FIELD_KINDS.get(field.type)


def _holds(kind: str, value: object) -> bool:
    """Whether a field of ``kind`` holds ``value`` exactly. A value that isn't a number is left to the parser."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return True
    if kind == _DOUBLE:
        return isinstance(value, float) or _exact_double(value)
    if isinstance(value, float) and not value.is_integer():
        return False
    low, high = (INT64_MIN, INT64_MAX) if kind == _INT64 else (0, UINT64_MAX)
    return low <= value <= high


def _exact_double(value: int) -> bool:
    try:
        return int(float(value)) == value
    except OverflowError:
        return False


# --- the typed values ----------------------------------------------------------------------------------------


def _typed_value(
    scope: str,
    name: str,
    type_name: PrimitiveType | str,
    pool_message: Mapping[str, Descriptor],
    activation: Mapping[str, object],
) -> object:
    value = activation[name]
    if isinstance(type_name, PrimitiveType):
        return _primitive_value(type_name, value)
    message_class = message_factory.GetMessageClass(pool_message[name])
    if not isinstance(value, dict):
        message = f"variable {name} doesn't read as its typed message"
        raise EvalRefused([eval_finding(ACTIVATION_INVALID, scope, message)])
    try:
        typed: Message = json_format.ParseDict(value, message_class(), ignore_unknown_fields=True)
    except (json_format.ParseError, TypeError, ValueError, AttributeError):
        message = f"variable {name} doesn't read as its typed message"
        raise EvalRefused([eval_finding(ACTIVATION_INVALID, scope, message)]) from None
    return typed


def _primitive_value(type_name: PrimitiveType, value: object) -> object:
    """``value`` as CEL reads a variable of ``type_name``. A JSON number the schema took as an integer, such as
    ``1.0`` or ``-0.0``, becomes an int for ``int`` and ``uint``, once ``_number_refusal`` has found it integral and
    in range; an int becomes a float for ``double`` once found exact."""
    if isinstance(value, bool):
        return value
    if type_name in (PrimitiveType.int, PrimitiveType.uint) and isinstance(value, float):
        return int(value)
    if type_name is PrimitiveType.double and isinstance(value, int):
        return float(value)
    return value
