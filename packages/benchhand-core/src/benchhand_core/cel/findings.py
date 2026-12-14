# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stable finding codes of the CEL host (spec 002, data-model.md, "Finding codes"), and the text rules its
findings follow (FR-049).

A finding names identifiers and types only. It never quotes an expression's literals, an activation value or a
path on the host: a packaged file is named in ``host_path`` by its path inside the installed distribution, such
as ``benchhand_contracts/cel/flow.gate.profile.json``, and a place in a file is its ``line`` and ``column``. The checker's own message is never passed on. It is matched
against the patterns of ``_ENGINE_MESSAGES``, whose captured parts must each read as an identifier, an operator or
a type, and an engine message that matches none becomes fixed text."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from benchhand_core.record.finding import Finding, Severity

if TYPE_CHECKING:
    from benchhand_core.cel.host import CheckIssue

NOT_CANONICAL = "cel.profile.not_canonical"
PROFILE_INVALID = "cel.profile.invalid"
UNKNOWN_TYPE = "cel.profile.unknown_type"
LIMIT_EXCEEDED = "cel.limit.exceeded"
DESCRIPTOR_SET_MISMATCH = "cel.descriptor_set.mismatch"
EXTENSION_UNSUPPORTED = "cel.extension.unsupported"
OPTION_UNSUPPORTED = "cel.option.unsupported"
CHECK_FAILED = "cel.check.failed"
CHECK_OUTPUT_TYPE = "cel.check.output_type"
ACTIVATION_INVALID = "cel.activation.invalid"
ACTIVATION_UNREPRESENTABLE = "cel.activation.unrepresentable"
EVAL_UNKNOWN = "cel.eval.unknown"
PRESENCE_UNGUARDED = "cel.presence.unguarded"
PRESENCE_HAS_ON_REQUIRED = "cel.presence.has_on_required"
PRESENCE_DYNAMIC_RECEIVER = "cel.presence.dynamic_receiver"

PROFILE_DIR = "benchhand_contracts/cel"
"""The folder a finding names a packaged profile file by: its place in the installed distribution."""
REINSTALL_ACTION = "Reinstall benchhand: no command repairs an installed file (FR-024)."


def packaged_file(file: str) -> str:
    """The name a finding gives the packaged profile file ``file``, such as
    ``benchhand_contracts/cel/flow.gate.binpb``."""
    return f"{PROFILE_DIR}/{file}"


def profile_finding(code: str, scope: str, file: str, message: str) -> Finding:
    """A refusal of scope ``scope``'s packaged profile file ``file``, named in ``host_path``."""
    return Finding(
        code=code,
        severity=Severity.error,
        host_path=packaged_file(file),
        subject=scope,
        message=message,
        action=REINSTALL_ACTION,
    )


def eval_finding(code: str, scope: str, message: str) -> Finding:
    """A refusal of an evaluation's activation, or the unknown result of a failed evaluation, in scope
    ``scope``. ``message`` names variables, fields and types only, never a value (FR-049)."""
    return Finding(code=code, severity=Severity.error, subject=scope, message=message)


def located_finding(
    scope: str, issue: CheckIssue, *, path: str | None = None, host_path: str | None = None
) -> Finding:
    """The finding of ``issue`` in scope ``scope``, whose ``line`` and ``column`` are 1-based places in the file
    that holds the expression: a project file by its ``path``, or a file in benchhand's package data or a
    provider's package by its ``host_path``. Exactly one is given. The place is in the fields, never in the
    message."""
    if (path is None) == (host_path is None):
        raise ValueError("a located finding names its file by path or by host_path, one of them")
    return Finding.model_validate(
        {
            "code": issue.code,
            "severity": Severity.error,
            "subject": scope,
            "message": issue.message,
            "line": issue.line,
            "column": issue.column,
            **({"path": path} if path is not None else {"host_path": host_path}),
        }
    )


# --- the checker's messages ---------------------------------------------------------------------------------

_IDENTIFIER = r"\.?[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
_FUNCTION = r"[A-Za-z0-9_.@!?:\[\]=<>&|+\-*/%]+"
_TYPE = r"[A-Za-z0-9_.%(), ]+"

_ENGINE_MESSAGES: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str]], ...] = (
    (
        re.compile(rf"undeclared reference to '({_IDENTIFIER})' \(in container '[A-Za-z0-9_.]*'\)"),
        lambda m: f"the scope declares no variable or function {m[1]}",
    ),
    (
        re.compile(rf"undefined field '({_IDENTIFIER})' not found in struct '({_TYPE})'"),
        lambda m: (
            f"{m[2]} has no field {m[1]} in this scope: the contract lacks it or the scope leaves it out"
        ),
    ),
    (
        re.compile(rf"found no matching overload for '({_FUNCTION})' applied to '\(({_TYPE})\)'"),
        lambda m: f"no overload of {m[1]} takes ({m[2]})",
    ),
    (
        re.compile(rf"expression of type '({_TYPE})' cannot be the operand of a select operation"),
        lambda m: f"a value of type {m[1]} has no fields to select",
    ),
    (
        re.compile(
            rf"expected type of field '({_IDENTIFIER})' is '({_TYPE})' but provided type is '({_TYPE})'"
        ),
        lambda m: f"field {m[1]} takes {m[2]}, not {m[3]}",
    ),
    (re.compile(r"has\(\) argument must be a field selection"), lambda m: "has() takes a field selection"),
    (re.compile(r"Syntax error: .*", re.DOTALL), lambda m: "the expression doesn't parse as CEL"),
)

UNRECOGNISED_MESSAGE = "the checker refuses the expression here"
NESTING_MESSAGE = "the expression nests deeper than the checker allows"
LATER_ISSUE_MESSAGE = "another checker issue at this position"
"""The message of every issue after a refusal's first. Only its location is verified against the source, so
none of the checker's text after the first header reaches a finding."""


def issue_message(engine_message: str) -> str:
    """The message of one checker issue, built from the identifiers and types the checker names in
    ``engine_message``, never from its other text."""
    for pattern, message in _ENGINE_MESSAGES:
        match = pattern.fullmatch(engine_message)
        if match is not None:
            return message(match)
    return UNRECOGNISED_MESSAGE
