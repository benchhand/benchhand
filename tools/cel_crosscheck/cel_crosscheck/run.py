# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Both checkers of record on every standalone expression of a flow (spec 002, FR-036; critique C2).

Each expression of the flow is checked against its slot's scope by the compile tool (``benchhand-celcheck check``)
and by the host (``CelHost.check``). Each checker gives a ``Verdict``: whether it accepts the expression, and the
output type it gives. ``problems`` names every way the two verdicts fail FR-036: they disagree on whether the
expression checks, they give different output types, both refuse it, or both accept it with a type other than its
slot's.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.schema_ids import contract_id
from benchhand_core.cel import CelHost
from benchhand_core.cel.findings import CHECK_OUTPUT_TYPE
from benchhand_core.cel.host import PACKAGED_PROFILES, SLOT_OUTPUT_TYPES
from benchhand_core.cel.profile import read_scope_declaration
from benchhand_core.flow.expressions import NotAnExpression, standalone_expressions
from strict_yaml import FormatError, parse_yaml

FLOW_SCHEMA = contract_id("flow/flow.schema.json")
"""The contract of the old flow.yaml, which the gate machinery of M5.7e still reads."""
SLOTS: Mapping[str, ScopeSlot] = {
    "gates": ScopeSlot.gate_requirement,
    "edges": ScopeSlot.edge_guard,
    "void_scope": ScopeSlot.void_scope,
    "stage_checks": ScopeSlot.stage_check,
    "reapproval_scope": ScopeSlot.approval_scope_selector,
}
"""The slot of each standalone expression of flow.yaml, by the top-level field it is under."""
TOOL_TIMEOUT_SECONDS = 60
"""How long one run of the compile tool may take. A tool that hangs is an infrastructure failure, not a verdict."""

_TOOL_TYPE = re.compile(r"the expression gives (.+?), not ")


class CrossCheckError(RuntimeError):
    """The cross-check can't run: no tool, an unreadable flow, a tool that fails other than by refusing."""


class ExpressionRefused(CrossCheckError):
    """A node of the flow that takes an expression holds a value that isn't text: a failed expression (exit 1),
    not a check that couldn't run."""


@dataclass(frozen=True)
class Verdict:
    """What one checker says of one expression."""

    accepted: bool
    output_type: str | None
    """The output type the checker gives, in CEL's notation; None when it refused before typing the expression."""


@dataclass(frozen=True)
class Case:
    """One standalone expression of the flow: where it is, the slot it fills, and its text."""

    pointer: str
    slot: ScopeSlot
    text: str


@dataclass(frozen=True)
class Outcome:
    """A case with the two verdicts and what is wrong with them; no problem means the case passes."""

    case: Case
    tool: Verdict
    host: Verdict
    problems: tuple[str, ...]


Checker = Callable[[ScopeSlot, str], Verdict]


def _toml_cases(flow: Path) -> list[Case]:
    """The conditions of a flow.toml, each in the ``flow_condition`` slot at its pointer. A file that isn't TOML,
    and a flow with no condition, raise ``CrossCheckError``."""
    try:
        data = tomllib.loads(flow.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise CrossCheckError(f"{flow} can't be read as TOML: {type(error).__name__}") from error
    found = [
        Case(f"/transitions/{index}/when/{position}/cel", ScopeSlot.flow_condition, condition["cel"])
        for index, transition in enumerate(data.get("transitions", []))
        for position, condition in enumerate(transition.get("when", []))
    ]
    if not found:
        raise CrossCheckError(f"{flow} has no condition, so nothing would be checked")
    return found


def cases(flow: Path) -> list[Case]:
    """The standalone expressions of ``flow``, found from the flow contract as the loader finds them, each with
    its slot. A flow.toml gives its conditions, all in the ``flow_condition`` slot. Raises ``CrossCheckError`` for a flow that isn't a YAML mapping, an expression the loader has no
    slot for, and a flow with no expression, which would pass with nothing checked."""
    if flow.suffix == ".toml":
        return _toml_cases(flow)
    try:
        data: Any = parse_yaml(flow.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, FormatError) as error:
        raise CrossCheckError(f"{flow} can't be read as YAML: {error}") from error
    if not isinstance(data, dict):
        raise CrossCheckError(f"{flow} isn't a mapping")
    found: list[Case] = []
    try:
        expressions = standalone_expressions(FLOW_SCHEMA, data, strict=True)
    except NotAnExpression as error:
        raise ExpressionRefused(f"{flow}: {error}") from error
    for expression in expressions:
        slot = SLOTS.get(expression.pointer.split("/")[1])
        if slot is None:
            raise CrossCheckError(f"{expression.pointer}: no slot of the flow takes an expression here")
        found.append(Case(expression.pointer, slot, expression.text))
    if not found:
        raise CrossCheckError(f"{flow} has no standalone expression, so nothing would be checked")
    return found


def scope_names() -> dict[ScopeSlot, str]:
    """The packaged scope that types each standalone slot of the flow, by the slot its declaration gives."""
    names: dict[ScopeSlot, str] = {}
    for entry in PACKAGED_PROFILES.iterdir():
        scope = entry.name.removesuffix(".declaration.json")
        if scope != entry.name:
            slot = read_scope_declaration(PACKAGED_PROFILES, scope).slot
            if slot in SLOTS.values() or slot is ScopeSlot.flow_condition:
                names[slot] = scope
    return names


def host_checker(scopes: Mapping[ScopeSlot, str]) -> Checker:
    """The host's verdict: ``CelHost.check`` against the scope of the slot, its presence refusals
    (``cel.presence.*``) counted as the compile tool's lint counts them."""
    host = CelHost(scopes)

    def check(slot: ScopeSlot, text: str) -> Verdict:
        _need_scope(scopes, slot)
        result = host.check(slot, text)
        return Verdict(not result.issues, result.output_type)

    return check


def tool_checker(tool: Path, scopes: Mapping[ScopeSlot, str]) -> Checker:
    """The compile tool's verdict: ``benchhand-celcheck check`` against the scope's packaged manifest.

    The tool prints nothing for an expression it accepts, and it accepts only one of its slot's type, so an
    accepted expression has the slot's type. A refusal for the type names the type it gave; any other refusal
    gives none. Exit 2, a tool that can't run or hangs, raises ``CrossCheckError``."""
    folder = Path(str(PACKAGED_PROFILES))

    def check(slot: ScopeSlot, text: str) -> Verdict:
        _need_scope(scopes, slot)
        manifest = folder / f"{scopes[slot]}.profile.json"
        try:
            # "--" keeps an expression that starts with a dash from being read as a flag.
            done = subprocess.run(
                [str(tool), "check", "--scope", str(manifest), "--", text],
                capture_output=True,
                text=True,
                check=False,
                timeout=TOOL_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CrossCheckError(f"{tool} didn't run: {error}") from error
        if done.returncode == 0:
            return Verdict(True, SLOT_OUTPUT_TYPES[slot])
        if done.returncode != 1:
            raise CrossCheckError(f"{tool} exited {done.returncode}: {done.stderr.strip()}")
        return Verdict(False, _tool_type(done.stdout))

    return check


def _need_scope(scopes: Mapping[ScopeSlot, str], slot: ScopeSlot) -> None:
    if slot not in scopes:
        raise CrossCheckError(f"no packaged scope types the {slot.value} slot")


def _tool_type(stdout: str) -> str | None:
    for line in stdout.splitlines():
        finding = json.loads(line)
        if finding.get("code") == CHECK_OUTPUT_TYPE:
            matched = _TOOL_TYPE.search(finding.get("message", ""))
            return matched[1] if matched else None
    return None


def problems(slot: ScopeSlot, tool: Verdict, host: Verdict) -> tuple[str, ...]:
    """Every way the verdicts of the two checkers on one expression fail FR-036."""
    wanted = SLOT_OUTPUT_TYPES[slot]
    found: list[str] = []
    if tool.accepted != host.accepted:
        found.append(
            f"the checkers disagree on whether it checks: celcheck {_word(tool)}, CelHost {_word(host)}"
        )
    if tool.output_type and host.output_type and tool.output_type != host.output_type:
        found.append(
            f"the checkers give different output types: celcheck {tool.output_type}, CelHost {host.output_type}"
        )
    if not tool.accepted and not host.accepted:
        found.append("both checkers refuse it")
    if tool.accepted and host.accepted and {tool.output_type, host.output_type} != {wanted}:
        found.append(
            f"both checkers accept it, with type {tool.output_type} and {host.output_type}, not the slot's {wanted}"
        )
    return tuple(found)


def _word(verdict: Verdict) -> str:
    return "accepts" if verdict.accepted else "refuses"


def cross_check(found: list[Case], tool: Checker, host: Checker) -> list[Outcome]:
    """Both checkers on every case, in order."""
    outcomes = []
    for case in found:
        tool_verdict = tool(case.slot, case.text)
        host_verdict = host(case.slot, case.text)
        outcomes.append(
            Outcome(case, tool_verdict, host_verdict, problems(case.slot, tool_verdict, host_verdict))
        )
    return outcomes
