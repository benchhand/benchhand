# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What an expression reads, by its syntax tree: each chain of member selections on a variable.

``reads(expression, path)`` parses ``expression`` without checking it, so it needs no scope, and tells whether one
of its selections reads the value at ``path``: the chain is ``path``, extends it or holds it. ``record .profile
.findings.size()``, a comment or a line break between its members reads ``("record", "profile", "findings")`` as
its plain form does, while a string that holds the same text reads nothing, and neither does a comprehension's own
variable of the same name. A ``has()`` reads the path it tests. The flow engine names the open profile findings
beside a refused rule that reads them this way (spec 001, FR-059).
"""

from __future__ import annotations

import functools
from typing import Any

from cel_expr_python import cel
from google.protobuf import any_pb2
from google.protobuf.message import DecodeError

from benchhand_core.cel.presence import Path, UnreadableExpression, _children, _kind, _select_path, expr_class

_PARSED_EXPR = "cel.expr.ParsedExpr"
_Expr = Any


def reads(expression: str, path: Path) -> bool:
    """Whether `expression` reads the value at `path`: a selection chain of it is `path`, extends it or holds it.
    Text that doesn't parse reads everything (fail closed): a caller that names what a rule reads names too much
    rather than too little."""
    found = selections(expression)
    if found is None:
        return True
    return any(chain[: len(path)] == path or path[: len(chain)] == chain for chain in found)


@functools.lru_cache(maxsize=512)
def selections(expression: str) -> frozenset[Path] | None:
    """Each longest chain of member selections on a free variable that `expression` holds, such as
    ``("record", "profile", "findings")``; None when it doesn't parse."""
    try:
        parsed = _env().compile(expression, disable_check=True).serialize()
        root = expr_class(_PARSED_EXPR).FromString(any_pb2.Any.FromString(parsed).value).expr
    except (RuntimeError, DecodeError, UnreadableExpression):
        return None
    return frozenset(_walk(root))


@functools.cache
def _env() -> cel.Env:
    return cel.NewEnv()


def _chain(expr: _Expr) -> Path | None:
    """The selection chain `expr` is: a variable and its selected members, or the path a ``has()`` tests."""
    if _kind(expr) == "select_expr" and expr.select_expr.test_only:
        operand = _select_path(expr.select_expr.operand)
        found = None if operand is None else (*operand, expr.select_expr.field)
    else:
        found = _select_path(expr)
    return None if found is None else (found[0].removeprefix("."), *found[1:])


def _walk(root: _Expr) -> set[Path]:
    found: set[Path] = set()
    pending: list[tuple[_Expr, frozenset[str]]] = [(root, frozenset())]
    while pending:
        expr, bound = pending.pop()
        chain = _chain(expr)
        if chain is not None:
            if chain[0] not in bound:
                found.add(chain)
        elif _kind(expr) == "comprehension_expr":
            loop = expr.comprehension_expr
            inner = bound | ({loop.iter_var, loop.iter_var2, loop.accu_var} - {""})
            pending += [(loop.iter_range, bound), (loop.accu_init, bound)]
            pending += [(part, inner) for part in (loop.loop_condition, loop.loop_step, loop.result)]
        else:
            pending += [(part, bound) for part, _ in _children(expr, frozenset())]
    return found
