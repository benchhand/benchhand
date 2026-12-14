# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CEL host adapter of spec 002 (ADR-0020): environment profiles, the checker of standalone expressions and
compiled programs, and their evaluation on a validated activation, on cel-expr-python."""

from benchhand_core.cel.activation import EvalRefused
from benchhand_core.cel.host import (
    CelHost,
    CheckedProgram,
    CheckIssue,
    CheckResult,
    Evaluation,
    LoadedScope,
    PreparedActivation,
    Program,
    ProgramRefused,
    ScopeIdentity,
    string_literal,
)
from benchhand_core.cel.profile import ScopeRefused

__all__ = [
    "CelHost",
    "CheckedProgram",
    "CheckIssue",
    "CheckResult",
    "EvalRefused",
    "Evaluation",
    "LoadedScope",
    "PreparedActivation",
    "Program",
    "ProgramRefused",
    "ScopeIdentity",
    "ScopeRefused",
    "string_literal",
]
