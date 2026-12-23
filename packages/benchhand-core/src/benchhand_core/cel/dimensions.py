# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dimension check of a design-parameter rule (spec 002, FR-044; research R17).

The design-parameter scope gives each parameter's ``default``, ``min`` and ``max`` in its dimension's canonical unit,
so a number a rule reads is a plain ``double`` and the checker can't tell a length from an angle.
``dimension_check`` walks the checked expression with each parameter quantity's dimension and refuses, with the two
sides it found, a comparison, sum or difference of values of two different dimensions.

What each subexpression carries:

- nothing: it reads no parameter value, such as a literal, which a rule writes in the canonical unit of the value
  it is compared with;
- a dimension, the exponent of each of the contract's dimensions (``length`` 1 for a length, ``length`` 1 and
  ``plane_angle`` -1 for a length over an angle), with the parameters it was read from. A ``ratio`` has no exponent,
  as a quotient of two values of one dimension has none;
- an opaque dimension, which matches no other: a parameter read by a computed name, a parameter whose three values
  don't share a dimension, or the result of a function the check doesn't know, such as ``math.sqrt``.

A product adds the exponents and a quotient subtracts them. A comparison (``<``, ``<=``, ``>``, ``>=``, ``==``,
``!=``, ``in``), a sum, a difference, a remainder, the branches of ``?:``, and the arguments of ``math.greatest``, ``math.least``, ``orValue`` and the rounding and sign functions must carry one
dimension, or nothing. The check is conservative: ``width * height`` against an area parameter is refused, because
the contract's dimensions aren't products of each other and their canonical units aren't always related by 1. A
parameter the part doesn't state reads as nothing: its evaluation fails (``cel.eval.unknown``), so it can't pass.

A rule reads a parameter statically as ``part.parameters.<name>``, ``part.parameters["<name>"]`` or their
optional forms (``.?<name>``, ``[?"<name>"]``), and each quantity of it as ``.default``, ``.min`` or ``.max`` and
``.value``. Each name read is reported, so a finding can name the parameters without their values (FR-049).

The check follows a parameter's dimension only from such a read, and only where the rule uses the value directly:
as an operand of a comparison or arithmetic, or as an argument of a function whose result the check types. An
item of a list literal, a key or value of a map literal, a field of a message literal or the range of a
comprehension that carries a dimension (an opaque one too) would carry it where the check can't follow it, such as
through a field of a map, so the check fails closed and reports the rule unresolved. ``part`` and
``part.parameters`` themselves may stand only where they give no value to read from: as the receiver of a read (by
a literal or a computed name), in ``has()``, as the map of ``in`` or ``size``, or as the range of a comprehension,
which binds the parameters' names. Anywhere else, such as a branch of ``?:`` or a comprehension's accumulator, an
alias of them would read parameters the check can't see, so the check reports the rule unresolved too.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from benchhand_core.cel.presence import Expr, checked_tree

__all__ = ["DimensionCheck", "Dimensions", "dimension_check"]

SCOPE_VARIABLE = "part"
PARAMETERS_FIELD = "parameters"
QUANTITY_FIELDS = frozenset({"default", "min", "max"})
NUMBER_FIELDS = frozenset({"value", "lower", "upper"})
DIMENSIONLESS = frozenset({"ratio"})
"""The dimensions whose canonical unit is a pure number, so a quotient of two like values compares with them."""

_COMPARISONS = frozenset({"_<_", "_<=_", "_>_", "_>=_", "_==_", "_!=_", "@in"})
_SAME = frozenset(
    {
        "_+_",
        "_-_",
        "_%_",
        "-_",
        "math.@max",
        "math.@min",
        "math.abs",
        "math.ceil",
        "math.floor",
        "math.round",
        "math.trunc",
        "double",
        "int",
        "uint",
        "orValue",
        "or",
        "value",
        "optional.of",
        "optional.ofNonZeroValue",
        "sort",
        "distinct",
        "reverse",
        "slice",
        "first",
        "last",
        "flatten",
        "dyn",
    }
)
"""The functions whose arguments must share a dimension, and whose result has it."""
_LOGICAL = frozenset({"_&&_", "_||_", "!_", "@not_strictly_false", "hasValue"})
_INDEX = frozenset({"_[_]", "_[?_]"})
_OPTIONAL_SELECT = "_?._"
_MAP_ARGUMENT = {"_[_]": 0, "_[?_]": 0, "@in": 1, "size": 0}
"""The functions that may take ``part.parameters`` itself, and the place of that argument among the call's parts."""


@dataclass(frozen=True)
class Dimension:
    """What a subexpression carries: the exponent of each dimension, or None for an opaque one, and the parameters
    it was read from, by name. A read by a computed name adds no name."""

    exponents: frozenset[tuple[str, int]] | None
    names: frozenset[str]

    def matches(self, other: Dimension) -> bool:
        return self.exponents is not None and self.exponents == other.exponents


Dimensions = Mapping[str, Mapping[str, str | None]]
"""Each parameter's name, to the dimension of each of its quantities (``default``, ``min``, ``max``). None is a
quantity whose unit has no dimension the table knows."""


@dataclass(frozen=True)
class DimensionCheck:
    """What the check found: each parameter the rule names, in name order, and, for a refused rule, the parameter
    names of the two sides that don't share a dimension, or ``unresolved`` for a rule that puts a parameter's value,
    ``part`` or ``part.parameters`` where the check can't follow it."""

    read: tuple[str, ...]
    mismatch: tuple[tuple[str, ...], tuple[str, ...]] | None
    unresolved: bool = False


class _Unresolved(Exception):
    pass


class _Mismatch(Exception):
    def __init__(self, left: Dimension, right: Dimension) -> None:
        self.sides = (tuple(sorted(left.names)), tuple(sorted(right.names)))
        super().__init__("two dimensions")


def dimension_check(payload: bytes, dimensions: Dimensions) -> DimensionCheck:
    """Check ``payload``, the serialized ``google.protobuf.Any`` of the ``cel.expr.CheckedExpr`` of a rule of the
    design-parameter scope, against ``dimensions``. Raises ``presence.UnreadableExpression`` when the bytes don't
    decode."""
    walk = _Walk(dimensions)
    try:
        walk.expr(checked_tree(payload), {})
    except _Mismatch as found:
        return DimensionCheck(tuple(sorted(walk.read)), found.sides)
    except _Unresolved:
        return DimensionCheck(tuple(sorted(walk.read)), None, unresolved=True)
    return DimensionCheck(tuple(sorted(walk.read)), None)


_Scope = dict[str, "Dimension | None"]


def _kind(expr: Expr) -> str | None:
    return expr.WhichOneof("expr_kind")


def _string_constant(expr: Expr) -> str | None:
    if _kind(expr) == "const_expr" and expr.const_expr.WhichOneof("constant_kind") == "string_value":
        return str(expr.const_expr.string_value)
    return None


def _call_parts(expr: Expr) -> list[Expr]:
    call = expr.call_expr
    return [*([call.target] if call.HasField("target") else []), *call.args]


def _member(expr: Expr) -> tuple[Expr, str | None] | None:
    """The receiver and the name of a field read: a select (not a ``has()``), an optional select, or an index or
    optional index; the name is None for a computed index. None for any other expression."""
    kind = _kind(expr)
    if kind == "select_expr" and not expr.select_expr.test_only:
        return expr.select_expr.operand, str(expr.select_expr.field)
    if kind != "call_expr" or expr.call_expr.HasField("target") or len(expr.call_expr.args) != 2:
        return None
    receiver, key = expr.call_expr.args
    if expr.call_expr.function == _OPTIONAL_SELECT or expr.call_expr.function in _INDEX:
        return receiver, _string_constant(key)
    return None


def _of_call(function: str, parts: list[Dimension | None]) -> Dimension | None:
    """The dimension of a call to ``function`` on arguments of dimension ``parts``, once comparisons, logic and
    an index into the parameters are dealt with."""
    if function == "_?_:_" and len(parts) == 3:
        return _combined(parts[1:])
    if function in ("_*_", "_/_") and len(parts) == 2:
        return _product(parts[0], parts[1], 1 if function == "_*_" else -1)
    if function in _SAME:
        return _combined(parts)
    if function in _INDEX or function == _OPTIONAL_SELECT:
        return parts[0]
    names = frozenset().union(*(part.names for part in parts if part is not None))
    return Dimension(None, names) if any(part is not None for part in parts) else None


def _combined(dimensions: list[Dimension | None]) -> Dimension | None:
    """The one dimension ``dimensions`` share, with all their names; raises ``_Mismatch`` at the first that differs."""
    found: Dimension | None = None
    for dimension in dimensions:
        if dimension is None:
            continue
        if found is None:
            found = dimension
            continue
        if not found.matches(dimension):
            raise _Mismatch(found, dimension)
        found = Dimension(found.exponents, found.names | dimension.names)
    return found


def _product(left: Dimension | None, right: Dimension | None, sign: int) -> Dimension | None:
    """The dimension of ``left * right`` (``sign`` 1) or ``left / right`` (``sign`` -1). A side that carries
    nothing, such as a literal, counts as a pure number."""
    if left is None and right is None:
        return None
    names = frozenset().union(*(side.names for side in (left, right) if side is not None))
    sides = [side.exponents if side is not None else frozenset() for side in (left, right)]
    if sides[0] is None or sides[1] is None:
        return Dimension(None, names)
    total: Counter[str] = Counter(dict(sides[0]))
    for name, power in sides[1]:
        total[name] += sign * power
    return Dimension(frozenset((name, power) for name, power in total.items() if power), names)


def _of(dimension: str | None, name: str) -> Dimension:
    if dimension is None:
        return Dimension(None, frozenset({name}))
    exponents = frozenset() if dimension in DIMENSIONLESS else frozenset({(dimension, 1)})
    return Dimension(exponents, frozenset({name}))


class _Walk:
    def __init__(self, dimensions: Dimensions) -> None:
        self.dimensions = dimensions
        self.read: set[str] = set()

    def expr(self, expr: Expr, scope: _Scope) -> Dimension | None:
        static = self._parameter_read(expr, scope)
        if static is not None:
            return static[0]
        if self._is_root(expr, scope):
            raise _Unresolved
        kind = _kind(expr)
        if kind == "ident_expr":
            return scope.get(str(expr.ident_expr.name))
        if kind == "select_expr":
            return self._select(expr, scope)
        if kind == "call_expr":
            return self._call(expr, scope)
        if kind == "list_expr":
            return self._plain(expr.list_expr.elements, scope)
        if kind == "struct_expr":
            return self._entries(expr, scope)
        if kind == "comprehension_expr":
            return self._comprehension(expr.comprehension_expr, scope)
        return None

    # --- the static reads of a parameter ---------------------------------------------------------------------

    def _is_root(self, expr: Expr, scope: _Scope) -> bool:
        """Whether ``expr`` is the scope's variable ``part``, or its ``part.parameters``."""
        if _kind(expr) == "ident_expr":
            return expr.ident_expr.name == SCOPE_VARIABLE and SCOPE_VARIABLE not in scope
        return self._is_parameters(expr, scope)

    def _map_use(self, expr: Expr, scope: _Scope) -> Dimension | None:
        """The dimension of ``expr`` where ``part.parameters`` gives no value to read from, which it then carries."""
        return None if self._is_parameters(expr, scope) else self.expr(expr, scope)

    def _is_parameters(self, expr: Expr, scope: _Scope) -> bool:
        """Whether ``expr`` is ``part.parameters`` of the scope's variable, not of a comprehension's own."""
        if _kind(expr) != "select_expr" or expr.select_expr.test_only:
            return False
        operand = expr.select_expr.operand
        return (
            expr.select_expr.field == PARAMETERS_FIELD
            and _kind(operand) == "ident_expr"
            and operand.ident_expr.name == SCOPE_VARIABLE
            and SCOPE_VARIABLE not in scope
        )

    def _parameter_read(self, expr: Expr, scope: _Scope) -> tuple[Dimension | None] | None:
        """The dimension of a read by literal names of a parameter, of one of its quantities or of one of their
        numbers, in a one-element tuple; None when ``expr`` is none of those reads."""
        chain: list[str] = []
        while len(chain) < 3:
            member = _member(expr)
            name = None if member is None else member[1]
            if member is None or name is None:
                return None
            expr = member[0]
            chain.append(name)
            if self._is_parameters(expr, scope):
                return self._named(list(reversed(chain)))
        return None

    def _named(self, chain: list[str]) -> tuple[Dimension | None] | None:
        """The dimension of ``part.parameters`` followed by the names of ``chain``: a parameter, a quantity of it
        or a number of that quantity."""
        name, *fields = chain
        if fields[:1] and fields[0] not in QUANTITY_FIELDS:
            return None
        if fields[1:] and fields[1] not in NUMBER_FIELDS:
            return None
        self.read.add(name)
        quantities = self.dimensions.get(name)
        if quantities is None:
            return (None,)
        if fields:
            return (_of(quantities.get(fields[0]), name),)
        found = set(quantities.values())
        return (_of(found.pop(), name) if len(found) == 1 else Dimension(None, frozenset({name})),)

    # --- every other expression ------------------------------------------------------------------------------

    def _select(self, expr: Expr, scope: _Scope) -> Dimension | None:
        if expr.select_expr.test_only:
            if not self._is_root(expr.select_expr.operand, scope):
                self.expr(expr.select_expr.operand, scope)
            return None
        operand = self.expr(expr.select_expr.operand, scope)
        return operand if expr.select_expr.field in QUANTITY_FIELDS | NUMBER_FIELDS else None

    def _call(self, expr: Expr, scope: _Scope) -> Dimension | None:
        function = str(expr.call_expr.function)
        place = _MAP_ARGUMENT.get(function)
        parts = [
            self._map_use(part, scope) if index == place else self.expr(part, scope)
            for index, part in enumerate(_call_parts(expr))
        ]
        if function in _COMPARISONS:
            _combined(parts)
            return None
        if function in _LOGICAL or not parts:
            return None
        if function in _INDEX and self._is_parameters(_call_parts(expr)[0], scope):
            return Dimension(None, frozenset())
        return _of_call(function, parts)

    def _plain(self, parts: Iterable[Expr], scope: _Scope) -> None:
        """Walk ``parts``, the items of a literal, each of which must carry no dimension; raises ``_Unresolved``
        at the first that does."""
        for part in parts:
            if self.expr(part, scope) is not None:
                raise _Unresolved

    def _entries(self, expr: Expr, scope: _Scope) -> None:
        for entry in expr.struct_expr.entries:
            keys = [entry.map_key] if entry.WhichOneof("key_kind") == "map_key" else []
            self._plain([*keys, entry.value], scope)

    def _comprehension(self, comprehension: Expr, scope: _Scope) -> Dimension | None:
        inner: _Scope = dict(scope)
        if self._map_use(comprehension.iter_range, scope) is not None:
            raise _Unresolved
        inner[str(comprehension.iter_var)] = None
        if comprehension.iter_var2:
            inner[str(comprehension.iter_var2)] = Dimension(None, frozenset())
        initial = self.expr(comprehension.accu_init, scope)
        inner[str(comprehension.accu_var)] = initial
        step = self.expr(comprehension.loop_step, inner)
        inner[str(comprehension.accu_var)] = _combined([initial, step])
        self.expr(comprehension.loop_condition, inner)
        self.expr(comprehension.loop_step, inner)
        return self.expr(comprehension.result, inner)
