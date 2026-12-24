# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine's CEL seam (spec 001, research R6; ADR-0020, "Engine roles").

`FlowCel` has the two operations the engine needs: `check(scope, expression)` at load and `eval(program,
activation)` at run time, the operation names of ADR-0020 and spec 002's FR-022 (ledger 002-M2). Spec 002's host
adapter implements it. Until that adapter lands, the default is `CelHostUnavailable`, which checks and evaluates
nothing, so every load refuses with `flow.load.cel_unavailable`: a flow that no checker of record has checked
never runs (constitution V).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.flow.activation_schema import FlowConditionActivation

from benchhand_core.cel.findings import (
    CHECK_OUTPUT_TYPE,
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
)
from benchhand_core.cel.host import CelHost, CheckedProgram, checked_payload
from benchhand_core.cel.presence import Expr, checked_tree

__all__ = [
    "CONDITION_SCOPE",
    "CelCheck",
    "CelHostUnavailable",
    "CelIssue",
    "CelUnavailableError",
    "FlowCel",
    "HostFlowCel",
    "ScopeSlot",
]


@dataclass(frozen=True)
class CelIssue:
    """One issue the checker found in an expression, at a 1-based line and column of the expression's text.

    `message` names identifiers and types only and holds no source text (spec 002, FR-049), so the loader can
    put it in a finding. `code` is the checker's finding code when it has one, such as spec 002's
    `cel.presence.unguarded` (FR-031), which the loader keeps."""

    line: int
    column: int
    message: str
    code: str | None = None


@dataclass(frozen=True)
class CelCheck:
    """What checking one expression gives: every issue, the checked output type, and the checked program when
    there is no issue."""

    issues: tuple[CelIssue, ...]
    output_type: str | None
    """The checked output type in CEL's notation, such as `bool`; None when the checker doesn't type."""
    program: object | None


class CelUnavailableError(RuntimeError):
    """No CEL checker of record is available, so nothing can be checked or evaluated."""


class FlowCel(Protocol):
    """The CEL operations the flow engine uses. Spec 002's `CelHost` implements them."""

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        """Check `expression` once against the scope that types `scope`'s slot."""
        ...

    def eval(self, program: object, activation: Mapping[str, object]) -> object:
        """Evaluate a program that `check` gave, without checking it again."""
        ...

    def constant(self, scope: ScopeSlot, program: object) -> object | None:
        """The value of a program that `check` gave for `scope`, when it is a constant: it reads no variable of
        its scope, so no activation is needed. None when it isn't one, or when it fails (fail closed)."""
        ...


# STUB(bhn-fl87): spec 002's host adapter replaces this default.
class CelHostUnavailable:
    """The `FlowCel` until spec 002's host adapter lands: it refuses every check and every evaluation."""

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        raise CelUnavailableError(scope.value)

    def eval(self, program: object, activation: Mapping[str, object]) -> object:
        raise CelUnavailableError("eval")

    def constant(self, scope: ScopeSlot, program: object) -> object | None:
        raise CelUnavailableError("constant")


CONDITION_SCOPE = "flow.condition"
"""The packaged scope that types a condition of flow.toml (`contracts/cel/scopes.yaml`)."""

_PRESENCE_CODES = frozenset({PRESENCE_UNGUARDED, PRESENCE_HAS_ON_REQUIRED, PRESENCE_DYNAMIC_RECEIVER})
OPTIONAL_FACTS = frozenset(
    name for name, field in FlowConditionActivation.model_fields.items() if not field.is_required()
)
"""The variables of the condition scope that an activation may leave out (`version` and `build`): the contract's
optional fields. A condition's other free identifiers are not facts: CEL type names such as `optional_type` are
identifiers too, and an identifier the scope doesn't declare is refused when the condition is checked."""


class HostFlowCel:
    """The `FlowCel` of flow.toml's conditions, over spec 002's `CelHost` and its typed `flow.condition` scope: a
    condition that reads a field the scope lacks, or that gives another type than bool, is refused at load, and an
    optional fact that no `has()` guards gives its presence finding.

    It serves the one slot `flow_condition`. `eval` gives the value of a program, or None when the evaluation gave
    no value (`cel.eval.unknown`), which a caller reads as unknown and never as true. It gives None too when the
    condition reads an optional fact the activation leaves out, such as `build` before a build exists, whatever the value
    CEL would give: `||` and `&&` absorb an unbound read, so `build.checks.size() > 0 || true` is true in CEL, and
    design-v8.7 section 5 has such a condition unknown, never met. Only this adapter does that; the host keeps
    CEL's own semantics for every other caller."""

    def __init__(self) -> None:
        self._host = CelHost({ScopeSlot.flow_condition: CONDITION_SCOPE})

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        result = self._host.check(scope, expression)
        issues = tuple(
            CelIssue(
                issue.line, issue.column, issue.message, issue.code if issue.code in _PRESENCE_CODES else None
            )
            for issue in result.issues
            if issue.code != CHECK_OUTPUT_TYPE
        )
        return CelCheck(issues, result.output_type, result.program)

    def eval(self, program: object, activation: Mapping[str, object]) -> object:
        if not isinstance(program, CheckedProgram):
            raise TypeError("eval takes a program that check gave")
        runnable = self._host.program(CONDITION_SCOPE, program)
        prepared = self._host.prepare(runnable, activation)  # an invalid activation is refused, as before
        if (variables_read(checked_tree(checked_payload(program))) & OPTIONAL_FACTS) - activation.keys():
            return None
        return self._host.eval(runnable, prepared).value

    def reads(self, program: object) -> frozenset[str]:
        """The scope variables that the checked ``program`` reads anywhere, such as ``record`` or ``build``, even in
        an operand that ``||``, ``&&`` or ``?:`` may skip: the facts its value can depend on."""
        if not isinstance(program, CheckedProgram):
            raise TypeError("reads takes a program that check gave")
        return variables_read(checked_tree(checked_payload(program)))

    def constant(self, scope: ScopeSlot, program: object) -> object | None:
        if not isinstance(program, CheckedProgram):
            raise TypeError("constant takes a program that check gave")
        return self._host.constant(scope, program).value


def variables_read(root: Expr) -> frozenset[str]:
    """The names of the variables that the checked expression `root` reads anywhere, even in an operand that `||`,
    `&&` or `?:` may skip. A comprehension's own variables aren't reads of the scope inside its body."""
    found: set[str] = set()
    pending: list[tuple[Expr, frozenset[str]]] = [(root, frozenset())]
    while pending:
        expr, local = pending.pop()
        kind = expr.WhichOneof("expr_kind")
        if kind == "ident_expr" and expr.ident_expr.name not in local:
            found.add(expr.ident_expr.name)
        pending.extend(_subexpressions(expr, kind, local))
    return frozenset(found)


def _subexpressions(expr: Expr, kind: str | None, local: frozenset[str]) -> list[tuple[Expr, frozenset[str]]]:
    """Each direct subexpression of `expr`, with the comprehension variables bound where it sits."""
    if kind == "select_expr":
        return [(expr.select_expr.operand, local)]
    if kind == "call_expr":
        call = expr.call_expr
        return [
            (part, local) for part in ([call.target] if call.HasField("target") else []) + list(call.args)
        ]
    if kind == "list_expr":
        return [(part, local) for part in expr.list_expr.elements]
    if kind == "struct_expr":
        return [
            (part, local)
            for entry in expr.struct_expr.entries
            for part in ([entry.map_key] if entry.WhichOneof("key_kind") == "map_key" else []) + [entry.value]
        ]
    if kind == "comprehension_expr":
        loop = expr.comprehension_expr
        inner = local | ({loop.iter_var, loop.iter_var2, loop.accu_var} - {""})
        return [(loop.iter_range, local), (loop.accu_init, local)] + [
            (part, inner) for part in (loop.loop_condition, loop.loop_step, loop.result)
        ]
    return []
