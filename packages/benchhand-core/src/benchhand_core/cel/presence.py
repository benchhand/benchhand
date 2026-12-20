# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The presence lint over a checked expression (spec 002, FR-031).

A typed read of an absent optional scalar gives its zero, so ``!record.selection.current`` would pass while the
selection-currency fact is absent (ADR-0020, "Presence semantics"). ``presence_refusals`` walks the
``cel.expr.CheckedExpr`` that ``CelHost.check`` serialized and gives the place and code of each refusal:

- ``cel.presence.unguarded``: a read of an optional or nullable field that no ``has()`` of the same path decides;
- ``cel.presence.has_on_required``: a ``has()`` on a required scalar, which is true whenever the value isn't its
  zero and so says nothing about presence.

The kinds of field come from the scope's descriptor set, which the generator writes from the contract (ADR-0017):
a field is optional when its descriptor says ``optional`` (an optional scalar or message of the contract), and
nullable when its type is a protobuf wrapper. A required scalar is a singular scalar that is neither.

A read is guarded only where FR-031 says: in the right operand of ``&&`` after ``has(p)``, in the right operand of
``||`` after ``!has(p)``, in the first branch of ``has(p) ? x : y`` and in the second branch of
``!has(p) ? x : y``. A guard protects only its own path, so every optional or nullable field of a read's path
needs its own guard. ``has(p) || p``, a guard on another path and a read whose operand isn't a path of selects are
refused. A read through the optional syntax (``a.?b``) isn't a select, so it isn't refused. A comprehension's own
variables shadow a guard on a path they root.

A select whose receiver isn't a message of the scope or a map, such as ``dyn(part).model_frame`` or a variable
of a heterogeneous list, can't be told optional from required, so ``cel.presence.dynamic_receiver`` refuses it
(fail closed). A map receiver is safe: a map key has no presence kind.

The bytes decode against ``cel-expr.binpb``, the descriptor set the generator builds from cel-spec's vendored
``checked.proto`` and ``syntax.proto`` (``tools/gen/contracts_gen/cel_expr``). Bytes that don't decode, or a
descriptor set that doesn't load, refuse the expression (fail closed).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import cache
from importlib.resources import files
from typing import Any

from google.protobuf import (
    any_pb2,
    descriptor_pb2,
    descriptor_pool,
    duration_pb2,
    empty_pb2,
    message_factory,
    struct_pb2,
    timestamp_pb2,
)
from google.protobuf.message import DecodeError

from benchhand_core.cel.findings import (
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
)

WRAPPER_TYPES = frozenset(
    f"google.protobuf.{name}Value"
    for name in ("Bool", "Bytes", "Double", "Float", "Int32", "Int64", "String", "UInt32", "UInt64")
)
"""The messages that a nullable scalar of the contract is typed by (ADR-0020)."""

Path = tuple[str, ...]
Expr = Any
"""One ``cel.expr.Expr``, a message built from the descriptor set of the vendored protos."""
_Guards = frozenset[Path]
_EXPR_DESCRIPTOR = ("cel", "cel-expr.binpb")
_CHECKED_EXPR_NAME = "cel.expr.CheckedExpr"
_RUNTIME = "google/protobuf/"
_RUNTIME_FILES = {
    file.name: file
    for file in (
        duration_pb2.DESCRIPTOR,
        empty_pb2.DESCRIPTOR,
        struct_pb2.DESCRIPTOR,
        timestamp_pb2.DESCRIPTOR,
    )
}
"""The imports the descriptor set leaves out, which protobuf's runtime holds."""


class UnreadableExpression(ValueError):
    """The checked expression's bytes don't decode as a ``CheckedExpr``, or the descriptor set that decodes them
    doesn't load."""


@cache
def expr_class(name: str) -> Any:
    """The message class `name` of the vendored CEL protos, such as ``cel.expr.CheckedExpr``, from ``cel-expr.binpb``
    in the installed ``benchhand-contracts``."""
    try:
        data = files("benchhand_contracts").joinpath(*_EXPR_DESCRIPTOR).read_bytes()
        pool = descriptor_pool.DescriptorPool()
        files_of_set = descriptor_pb2.FileDescriptorSet.FromString(data).file
        for dependency in sorted(
            {d for proto in files_of_set for d in proto.dependency if d.startswith(_RUNTIME)}
        ):
            pool.AddSerializedFile(_RUNTIME_FILES[dependency].serialized_pb)
        for proto in files_of_set:
            pool.AddSerializedFile(proto.SerializeToString())
        return message_factory.GetMessageClass(pool.FindMessageTypeByName(name))
    except (OSError, DecodeError, KeyError, TypeError, ValueError):
        raise UnreadableExpression from None


def _checked_expr_class() -> Any:
    """The ``CheckedExpr`` message class."""
    return expr_class(_CHECKED_EXPR_NAME)


@dataclass(frozen=True)
class Refusal:
    """One refusal: the code-point offset in its expression of the read, and the finding code."""

    offset: int
    code: str


class FieldKind(Enum):
    optional = "optional"
    required_scalar = "required_scalar"
    other = "other"


@dataclass(frozen=True)
class _Checked:
    """The parts of a ``CheckedExpr`` the lint reads: each expression's type, each expression's offset in code
    points, the scope's descriptor pool, and the refusals so far."""

    types: dict[int, Any]
    positions: dict[int, int]
    pool: descriptor_pool.DescriptorPool
    refused: list[Refusal]


def _field_kind(pool: descriptor_pool.DescriptorPool, message: str, name: str) -> FieldKind:
    """What the scope's descriptor says of field ``name`` of ``message``. Raises ``UnreadableExpression`` for a
    message or field the pool doesn't hold."""
    try:
        field = pool.FindMessageTypeByName(message).fields_by_name[name]
    except KeyError:
        raise UnreadableExpression from None
    if field.is_repeated:
        return FieldKind.other
    target = field.message_type
    if target is not None and target.full_name in WRAPPER_TYPES:
        return FieldKind.optional
    oneof = field.containing_oneof
    if oneof is not None and oneof.name == f"_{field.name}":
        return FieldKind.optional  # protoc's synthetic oneof of a proto3 ``optional`` field
    return FieldKind.other if target is not None else FieldKind.required_scalar


def _kind(expr: Expr) -> str | None:
    return expr.WhichOneof("expr_kind")


def _select_path(expr: Expr) -> Path | None:
    """The names of a chain of selects on one identifier, such as ``("record", "selection", "current")``; None
    for any other expression, or for a chain through ``has()``."""
    names: list[str] = []
    while _kind(expr) == "select_expr" and not expr.select_expr.test_only:
        names.append(expr.select_expr.field)
        expr = expr.select_expr.operand
    if _kind(expr) != "ident_expr":
        return None
    return (expr.ident_expr.name, *reversed(names))


def _call(expr: Expr) -> tuple[str, list[Expr]] | None:
    """A global call's function and arguments; None for a member call or another kind."""
    if _kind(expr) != "call_expr" or expr.call_expr.HasField("target"):
        return None
    return expr.call_expr.function, list(expr.call_expr.args)


def _holds(expr: Expr, truth: bool) -> _Guards:
    """Each path whose presence ``expr`` giving ``truth`` proves: ``has(p)`` true, ``!has(p)`` false, both operands
    of a true ``&&`` and both of a false ``||``."""
    if _kind(expr) == "select_expr" and expr.select_expr.test_only:
        operand = _select_path(expr.select_expr.operand)
        return (
            frozenset({(*operand, expr.select_expr.field)}) if truth and operand is not None else frozenset()
        )
    call = _call(expr)
    if call is None:
        return frozenset()
    function, args = call
    if function == "!_" and len(args) == 1:
        return _holds(args[0], not truth)
    if len(args) == 2 and (function, truth) in (("_&&_", True), ("_||_", False)):
        return _holds(args[0], truth) | _holds(args[1], truth)
    return frozenset()


def _guarded_operands(expr: Expr, guarded: _Guards) -> list[tuple[Expr, _Guards]] | None:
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


def _comprehension_children(comprehension: Expr, guarded: _Guards) -> list[tuple[Expr, _Guards]]:
    """A comprehension's range and initial value see ``guarded``; its condition, step and result see it without
    the paths its own variables shadow."""
    shadowed = {comprehension.iter_var, comprehension.iter_var2, comprehension.accu_var} - {""}
    inner = frozenset(path for path in guarded if path[0] not in shadowed)
    outer = [comprehension.iter_range, comprehension.accu_init]
    body = [comprehension.loop_condition, comprehension.loop_step, comprehension.result]
    return [(part, guarded) for part in outer] + [(part, inner) for part in body]


def _children(expr: Expr, guarded: _Guards) -> list[tuple[Expr, _Guards]]:
    """Each subexpression of ``expr`` with the paths guarded in it."""
    logical = _guarded_operands(expr, guarded)
    if logical is not None:
        return logical
    kind = _kind(expr)
    parts: list[Expr] = []
    if kind == "select_expr":
        parts = [expr.select_expr.operand]
    elif kind == "call_expr":
        target = [expr.call_expr.target] if expr.call_expr.HasField("target") else []
        parts = [*target, *expr.call_expr.args]
    elif kind == "list_expr":
        parts = list(expr.list_expr.elements)
    elif kind == "struct_expr":
        for entry in expr.struct_expr.entries:
            keys = [entry.map_key] if entry.WhichOneof("key_kind") == "map_key" else []
            parts += [*keys, entry.value]
    elif kind == "comprehension_expr":
        return _comprehension_children(expr.comprehension_expr, guarded)
    return [(part, guarded) for part in parts]


def _refusal(expr: Expr, guarded: _Guards, checked: _Checked) -> Refusal | None:
    """The refusal of ``expr``, or None: a select on a receiver that is neither a message nor a map, a select of
    an optional field no guard decides, or a ``has()`` of a required scalar."""
    if _kind(expr) != "select_expr":
        return None
    select = expr.select_expr
    receiver = checked.types.get(select.operand.id)
    receiver_kind = None if receiver is None else receiver.WhichOneof("type_kind")
    if receiver_kind == "map_type":
        return None
    at = _start(expr, checked)
    if receiver is None or receiver_kind != "message_type":
        return Refusal(at, PRESENCE_DYNAMIC_RECEIVER)
    kind = _field_kind(checked.pool, receiver.message_type, select.field)
    if select.test_only:
        return Refusal(at, PRESENCE_HAS_ON_REQUIRED) if kind is FieldKind.required_scalar else None
    if kind is FieldKind.optional and _select_path(expr) not in guarded:
        return Refusal(at, PRESENCE_UNGUARDED)
    return None


def _walk(root: Expr, checked: _Checked) -> None:
    pending: list[tuple[Expr, _Guards]] = [(root, frozenset())]
    while pending:
        expr, guarded = pending.pop()
        refusal = _refusal(expr, guarded, checked)
        if refusal is not None:
            checked.refused.append(refusal)
        pending.extend(_children(expr, guarded))


def _start(expr: Expr, checked: _Checked) -> int:
    """The offset of a read's first identifier, or of the read itself when it has none."""
    while _kind(expr) == "select_expr":
        expr = expr.select_expr.operand
    return checked.positions.get(expr.id, 0)


def _checked(payload: bytes, pool: descriptor_pool.DescriptorPool) -> tuple[Expr, _Checked]:
    try:
        decoded = _checked_expr_class().FromString(any_pb2.Any.FromString(payload).value)
    except DecodeError:
        raise UnreadableExpression from None
    positions = dict(decoded.source_info.positions)
    return decoded.expr, _Checked(dict(decoded.type_map), positions, pool, [])


def checked_tree(payload: bytes) -> Expr:
    """The root ``cel.expr.Expr`` of ``payload``, the serialized ``google.protobuf.Any`` of a ``cel.expr.CheckedExpr``,
    for a lint over its tree. Raises ``UnreadableExpression`` when the bytes don't decode."""
    try:
        return _checked_expr_class().FromString(any_pb2.Any.FromString(payload).value).expr
    except DecodeError:
        raise UnreadableExpression from None


def presence_refusals(payload: bytes, pool: descriptor_pool.DescriptorPool) -> tuple[Refusal, ...]:
    """The refusals of ``payload``, the serialized ``google.protobuf.Any`` of a ``cel.expr.CheckedExpr`` whose
    messages ``pool`` holds, in source order. Raises ``UnreadableExpression`` when the bytes don't decode, or name
    a message or field the pool doesn't hold."""
    root, checked = _checked(payload, pool)
    _walk(root, checked)
    return tuple(sorted(checked.refused, key=lambda refusal: refusal.offset))
