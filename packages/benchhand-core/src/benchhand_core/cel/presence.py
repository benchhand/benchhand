# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The presence lint over a checked expression (spec 002, FR-031), in the narrow form one optional fact needs.

A typed read of an absent optional scalar gives its zero, so ``!record.selection.current`` would pass while the
selection-currency fact is absent (ADR-0020, "Presence semantics"). ``unguarded_reads`` walks the
``cel.expr.CheckedExpr`` that ``CelHost.check`` serialized and gives the place of each read of a field in
``LINTED_FIELDS`` that no ``has()`` of the same path decides. A read is guarded only where FR-031 says: in the
right operand of ``&&`` after ``has(p)``, in the right operand of ``||`` after ``!has(p)``, in the first branch of
``has(p) ? x : y`` and in the second branch of ``!has(p) ? x : y``. ``has(p) || p``, a guard on another path and
a read whose operand isn't a path of selects are refused. A read through the optional syntax (``a.?b``) isn't a
select, so it isn't refused. A comprehension's own variables shadow a guard on a path they root.

The bytes are read by their protobuf wire format, with the field numbers of cel-spec's ``syntax.proto`` and
``checked.proto``. Bytes that don't read refuse the expression (fail closed).

STUB(bhn-63b): the full lint covers every optional and nullable field, refuses ``has()`` on a required one
(``cel.presence.has_on_required``), runs the shared case file with the compile tool's lint, and reads the vendored
``cel.expr`` protos. This one lints only ``LINTED_FIELDS``.
"""

from __future__ import annotations

from dataclasses import dataclass

from google.protobuf import any_pb2
from google.protobuf.message import DecodeError

LINTED_FIELDS: frozenset[tuple[str, str]] = frozenset(
    {("benchhand.contracts.flow.activation.SelectionFacts", "current")}
)
"""Each optional field the lint refuses an unguarded read of, as its message's full name and the field's name:
spec 013's selection-currency fact (spec 001, FR-060; spec 013, FR-074)."""

_CHECKED_EXPR, _TYPE_MAP, _SOURCE_INFO = 4, 3, 5
_POSITIONS = 4
_MESSAGE_TYPE = 9
_EXPR_ID = 2
_IDENT, _SELECT, _CALL, _LIST, _STRUCT, _COMPREHENSION = 4, 5, 6, 7, 8, 9
_ENTRY_MAP_KEY, _ENTRY_VALUE = 3, 4
_COMPREHENSION_SCOPE = (2, 4)
"""``iter_range`` and ``accu_init``, which run outside the loop's variables."""
_COMPREHENSION_BODY = (5, 6, 7)
"""``loop_condition``, ``loop_step`` and ``result``, which see ``iter_var``, ``iter_var2`` and ``accu_var``."""
_COMPREHENSION_VARIABLES = (1, 3, 8)

Path = tuple[str, ...]
_Fields = dict[int, list[int | bytes]]


class UnreadableExpression(ValueError):
    """The checked expression's bytes don't read as a ``CheckedExpr``."""


def _varint(data: bytes, index: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if index >= len(data) or shift > 63:
            raise UnreadableExpression
        byte = data[index]
        value |= (byte & 0x7F) << shift
        index += 1
        shift += 7
        if byte < 0x80:
            return value, index


def _fields(data: bytes) -> _Fields:
    """Each field of one message's wire bytes, by number: a varint as an int, a length-delimited value as bytes.
    A fixed-width value is skipped; a group or a cut value refuses."""
    found: _Fields = {}
    index = 0
    while index < len(data):
        key, index = _varint(data, index)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, index = _varint(data, index)
            found.setdefault(number, []).append(value)
        elif wire == 2:
            size, index = _varint(data, index)
            if index + size > len(data):
                raise UnreadableExpression
            found.setdefault(number, []).append(data[index : index + size])
            index += size
        elif wire in (1, 5):
            index += 8 if wire == 1 else 4
        else:
            raise UnreadableExpression
    if index != len(data):
        raise UnreadableExpression
    return found


def _int(fields: _Fields, number: int) -> int:
    values = fields.get(number, [0])
    return values[-1] if isinstance(values[-1], int) else 0


def _bytes(fields: _Fields, number: int) -> bytes:
    values = fields.get(number, [b""])
    if not isinstance(values[-1], bytes):
        raise UnreadableExpression
    return values[-1]


def _text(fields: _Fields, number: int) -> str:
    try:
        return _bytes(fields, number).decode("utf-8")
    except UnicodeDecodeError:
        raise UnreadableExpression from None


def _messages(fields: _Fields, number: int) -> list[bytes]:
    values = fields.get(number, [])
    if not all(isinstance(value, bytes) for value in values):
        raise UnreadableExpression
    return [value for value in values if isinstance(value, bytes)]


@dataclass(frozen=True)
class _Expr:
    """One ``cel.expr.Expr``: its id, which of its kinds it is, and that kind's fields."""

    id: int
    kind: int
    body: _Fields


def _expr(data: bytes) -> _Expr:
    fields = _fields(data)
    kinds = [number for number in fields if number != _EXPR_ID]
    kind = kinds[0] if len(kinds) == 1 else 0
    body = _fields(_bytes(fields, kind)) if kind else {}
    return _Expr(_int(fields, _EXPR_ID), kind, body)


@dataclass(frozen=True)
class _Checked:
    """The parts of a ``CheckedExpr`` the lint reads: each expression's message type, each expression's offset in
    code points, and the offsets of the reads it refuses."""

    types: dict[int, str]
    positions: dict[int, int]
    refused: list[int]


def _select_path(expr: _Expr) -> Path | None:
    """The names of a chain of selects on one identifier, such as ``("record", "selection", "current")``; None
    for any other expression, or for a chain through ``has()``."""
    names: list[str] = []
    while expr.kind == _SELECT and not _int(expr.body, 3):
        names.append(_text(expr.body, 2))
        expr = _expr(_bytes(expr.body, 1))
    if expr.kind != _IDENT:
        return None
    return (_text(expr.body, 1), *reversed(names))


def _call(expr: _Expr) -> tuple[str, list[_Expr]] | None:
    """A global call's function and arguments; None for a member call or another kind."""
    if expr.kind != _CALL or 1 in expr.body:
        return None
    return _text(expr.body, 2), [_expr(arg) for arg in _messages(expr.body, 3)]


def _holds(expr: _Expr, truth: bool) -> frozenset[Path]:
    """Each path whose presence ``expr`` giving ``truth`` proves: ``has(p)`` true, ``!has(p)`` false, both operands
    of a true ``&&`` and both of a false ``||``."""
    if expr.kind == _SELECT and _int(expr.body, 3):
        operand = _select_path(_expr(_bytes(expr.body, 1)))
        return frozenset({(*operand, _text(expr.body, 2))}) if truth and operand is not None else frozenset()
    call = _call(expr)
    if call is None:
        return frozenset()
    function, args = call
    if function == "!_" and len(args) == 1:
        return _holds(args[0], not truth)
    if len(args) == 2 and (function, truth) in (("_&&_", True), ("_||_", False)):
        return _holds(args[0], truth) | _holds(args[1], truth)
    return frozenset()


def _guarded_operands(expr: _Expr, guarded: frozenset[Path]) -> list[tuple[_Expr, frozenset[Path]]] | None:
    """Each operand of a logical operator with the paths guarded in it; None when ``expr`` isn't one."""
    call = _call(expr)
    if call is None:
        return None
    function, args = call
    if function == "_&&_" and len(args) == 2:
        return [(args[0], guarded), (args[1], guarded | _holds(args[0], True))]
    if function == "_||_" and len(args) == 2:
        return [(args[0], guarded), (args[1], guarded | _holds(args[0], False))]
    if function == "_?_:_" and len(args) == 3:
        condition = args[0]
        return [
            (condition, guarded),
            (args[1], guarded | _holds(condition, True)),
            (args[2], guarded | _holds(condition, False)),
        ]
    return None


def _children(expr: _Expr, guarded: frozenset[Path]) -> list[tuple[_Expr, frozenset[Path]]]:
    """Each subexpression of ``expr`` with the paths guarded in it."""
    logical = _guarded_operands(expr, guarded)
    if logical is not None:
        return logical
    body = expr.body
    if expr.kind == _SELECT:
        return [(_expr(_bytes(body, 1)), guarded)]
    if expr.kind == _CALL:
        return [(_expr(part), guarded) for number in (1, 3) for part in _messages(body, number)]
    if expr.kind == _LIST:
        return [(_expr(part), guarded) for part in _messages(body, 1)]
    if expr.kind == _STRUCT:
        entries = [_fields(entry) for entry in _messages(body, 2)]
        parts = [
            part
            for entry in entries
            for number in (_ENTRY_MAP_KEY, _ENTRY_VALUE)
            for part in _messages(entry, number)
        ]
        return [(_expr(part), guarded) for part in parts]
    if expr.kind == _COMPREHENSION:
        shadowed = {_text(body, number) for number in _COMPREHENSION_VARIABLES} - {""}
        inner = frozenset(path for path in guarded if path[0] not in shadowed)
        outer = [
            (_expr(part), guarded) for number in _COMPREHENSION_SCOPE for part in _messages(body, number)
        ]
        return outer + [
            (_expr(part), inner) for number in _COMPREHENSION_BODY for part in _messages(body, number)
        ]
    return []


def _linted(expr: _Expr, checked: _Checked) -> bool:
    if expr.kind != _SELECT or _int(expr.body, 3):
        return False
    operand = _expr(_bytes(expr.body, 1))
    return (checked.types.get(operand.id, ""), _text(expr.body, 2)) in LINTED_FIELDS


def _walk(root: _Expr, checked: _Checked) -> None:
    pending: list[tuple[_Expr, frozenset[Path]]] = [(root, frozenset())]
    while pending:
        expr, guarded = pending.pop()
        if _linted(expr, checked) and _select_path(expr) not in guarded:
            checked.refused.append(_start(expr, checked))
        pending.extend(_children(expr, guarded))


def _start(expr: _Expr, checked: _Checked) -> int:
    """The offset of a read's first identifier, or of the read itself when it has none."""
    while expr.kind == _SELECT:
        expr = _expr(_bytes(expr.body, 1))
    return checked.positions.get(expr.id, 0)


def _checked(payload: bytes) -> tuple[_Expr, _Checked]:
    try:
        wrapped = any_pb2.Any.FromString(payload)
    except DecodeError:
        raise UnreadableExpression from None
    fields = _fields(wrapped.value)
    types = {}
    for entry in map(_fields, _messages(fields, _TYPE_MAP)):
        kind = _fields(_bytes(entry, 2))
        if _MESSAGE_TYPE in kind:
            types[_int(entry, 1)] = _text(kind, _MESSAGE_TYPE)
    source = _fields(_bytes(fields, _SOURCE_INFO))
    positions = {_int(entry, 1): _int(entry, 2) for entry in map(_fields, _messages(source, _POSITIONS))}
    return _expr(_bytes(fields, _CHECKED_EXPR)), _Checked(types, positions, [])


def unguarded_reads(payload: bytes) -> tuple[int, ...]:
    """The code-point offset in its expression of each read of a ``LINTED_FIELDS`` field in ``payload``, the
    serialized ``google.protobuf.Any`` of a ``cel.expr.CheckedExpr``, that no ``has()`` guards, in source order.
    Raises ``UnreadableExpression`` when the bytes don't read."""
    root, checked = _checked(payload)
    _walk(root, checked)
    return tuple(sorted(checked.refused))
