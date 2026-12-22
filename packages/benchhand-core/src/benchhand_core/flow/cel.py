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

from benchhand_core.cel.findings import (
    CHECK_OUTPUT_TYPE,
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
)
from benchhand_core.cel.host import CelHost, CheckedProgram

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


class HostFlowCel:
    """The `FlowCel` of flow.toml's conditions, over spec 002's `CelHost` and its typed `flow.condition` scope: a
    condition that reads a field the scope lacks, or that gives another type than bool, is refused at load, and an
    optional fact that no `has()` guards gives its presence finding.

    It serves the one slot `flow_condition`. `eval` gives the value of a program, or None when the evaluation gave
    no value (`cel.eval.unknown`), which a caller reads as unknown and never as true."""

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
        return self._host.eval(self._host.program(CONDITION_SCOPE, program), activation).value

    def constant(self, scope: ScopeSlot, program: object) -> object | None:
        if not isinstance(program, CheckedProgram):
            raise TypeError("constant takes a program that check gave")
        return self._host.constant(scope, program).value
