# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Step 1 of ``load_scope_file``: reading the scope file as YAML and judging it against its contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts.finding import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.validation import I_JSON_RULE, ContractViolation, violations

from .cel_scopes_model import _FILE_ACTION, FILE_INVALID, SCOPE_FILE, SCOPE_SCHEMA_ID, ScopeFileRefused
from .cel_scopes_schemas import _Schemas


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
