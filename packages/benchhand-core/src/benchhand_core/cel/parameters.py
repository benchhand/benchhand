# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rules across one part's design parameters, checked and evaluated when the flow loads (spec 002, FR-044 and
FR-049; research R17; lead decision 002-Q2).

A part states its rules in ``parameter_rules`` of ``part.yaml`` (``record/part`` 2.1.0), each a condition and a
message, beside its ``parameters``. ``check_parameter_rules`` checks each condition in the ``part.design_parameters``
scope, like a standalone expression with a ``bool`` output and the presence lint, and then with
``dimensions.dimension_check``. The scope's one variable, ``part``, holds the part's parameters with each
``default``, ``min`` and ``max`` converted to its dimension's canonical unit (spec 005, ``units.to_canonical``), so
that a rule never compares values in two units.

The outcomes, each finding at the part's file and the rule's pointer, and naming the part and the rule:

- a condition that doesn't check gives the checker's issue, and one that compares, adds or subtracts two
  parameters of different dimensions gives ``cel.parameters.dimension_mismatch``, naming the parameters of both
  sides. Either refuses the load, like a refused standalone expression, and no rule is evaluated. So does one that
  puts a parameter's value, ``part`` or ``part.parameters`` where the dimension check can't follow it, such as in a
  list, a map or a message, with ``cel.parameters.unresolved_read``;
- a condition that holds gives no finding;
- a false condition gives an error ``cel.parameters.rule_failed`` whose message is the rule's. The load goes on, so
  the author can correct the part (owner decision on analyze question 1);
- a condition that can't be decided gives ``cel.eval.unknown`` (FR-028), never a pass. So does every rule of a part
  whose parameters don't convert to their canonical units.

The rule's message is authored text (FR-049): ``rule_lists.authored_text`` bounds it to 1 KiB and escapes its control
characters. A finding names the parameters the condition reads, never their values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.record.part_schema import ParameterRule, ParameterSpec, Part
from benchhand_contracts.quantity import unit_entry

from benchhand_core.cel.activation import EvalRefused
from benchhand_core.cel.dimensions import Dimensions, dimension_check
from benchhand_core.cel.findings import (
    CHECK_FAILED,
    EVAL_UNKNOWN,
    PARAMETERS_DIMENSION_MISMATCH,
    PARAMETERS_RULE_FAILED,
    PARAMETERS_UNRESOLVED_READ,
)
from benchhand_core.cel.host import CelHost, CheckedProgram, checked_payload
from benchhand_core.cel.presence import UnreadableExpression
from benchhand_core.cel.rule_lists import authored_text
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.units import Unknown, to_canonical

__all__ = [
    "DESIGN_PARAMETERS_SCOPE",
    "ParameterRulesCheck",
    "check_parameter_rules",
    "design_parameters_host",
]

DESIGN_PARAMETERS_SCOPE = "part.design_parameters"
"""The scope of ``contracts/cel/scopes.yaml`` that types the ``design_parameters`` slot."""
_QUANTITIES = ("default", "min", "max")
_UNREADABLE_MESSAGE = "the dimension check can't read the checked condition"
_ACTIVATION_MESSAGE = "the part's parameters don't form the scope's activation"
_COMPUTED_NAME = "a parameter read by a computed name"
_UNRESOLVED_MESSAGE = "the condition puts a parameter's value, part or part.parameters where the dimension check can't follow it"
_UNRESOLVED_ACTION = (
    "Use a parameter's value directly, read as part.parameters.<name>, such as part.parameters.<name>.default.value; "
    "don't put it in a list, map or message, and don't hold part or part.parameters in one or in a ?: branch."
)


@dataclass(frozen=True)
class ParameterRulesCheck:
    """What the rules of one part gave: their findings in rule order, and whether the load stops (``refused``), for
    a condition that doesn't check or mixes dimensions."""

    findings: tuple[Finding, ...]
    refused: bool


@dataclass(frozen=True)
class _Checked:
    name: str
    program: CheckedProgram
    read: tuple[str, ...]


def design_parameters_host() -> CelHost:
    """A host that types the ``design_parameters`` slot by its packaged scope."""
    return CelHost({ScopeSlot.design_parameters: DESIGN_PARAMETERS_SCOPE})


def check_parameter_rules(
    part: Part, *, host: CelHost | None = None, path: str | None = None
) -> ParameterRulesCheck:
    """Check and evaluate each rule of ``part``, a validated part record, as the module describes. ``path`` is the
    part's file in the project, ``design/parts/<PN>/part.yaml`` by default; ``host`` types the ``design_parameters``
    slot, ``design_parameters_host()`` by default. Raises ``ScopeRefused`` when the packaged scope can't be
    loaded."""
    rules = part.parameter_rules or {}
    if not rules:
        return ParameterRulesCheck((), False)
    host = host or design_parameters_host()
    where = _Where(part.pn, path)
    parameters = part.parameters or {}
    dimensions = _dimensions(parameters)
    checked: list[_Checked] = []
    refusals: list[Finding] = []
    for name, rule in rules.items():
        found = _check(host, where, name, rule.condition, dimensions)
        if isinstance(found, _Checked):
            checked.append(found)
        else:
            refusals.extend(found)
    if refusals:
        return ParameterRulesCheck(tuple(refusals), True)
    return ParameterRulesCheck(tuple(_evaluated(host, where, parameters, checked, rules)), False)


@dataclass(frozen=True)
class _Where:
    """The part a finding names, and its file."""

    pn: str
    given_path: str | None

    @property
    def path(self) -> str:
        return self.given_path or f"design/parts/{self.pn}/part.yaml"

    def finding(self, code: str, rule: str, message: str, action: str | None = None) -> Finding:
        at = pointer("parameter_rules", rule, "condition")
        text = f"part {self.pn}, rule {rule}: {message}"
        return error(code, self.path, text, pointer=at, subject=self.pn, action=action)


def _dimensions(parameters: Mapping[str, ParameterSpec]) -> Dimensions:
    """Each parameter's quantities, by name, to the dimension of its unit."""
    found: dict[str, dict[str, str | None]] = {}
    for name, spec in parameters.items():
        quantities = {}
        for quantity in _QUANTITIES:
            entry = unit_entry(getattr(spec, quantity).root.units.value)
            quantities[quantity] = None if entry is None else entry.dimension
        found[name] = quantities
    return found


def _check(
    host: CelHost, where: _Where, name: str, condition: str, dimensions: Dimensions
) -> _Checked | list[Finding]:
    result = host.check(ScopeSlot.design_parameters, condition)
    if result.issues or result.program is None:
        return [
            where.finding(
                issue.code,
                name,
                f"{issue.message}, at line {issue.line}, column {issue.column} of the condition",
            )
            for issue in result.issues
        ] or [where.finding(CHECK_FAILED, name, "the checker gave no checked program for the condition")]
    try:
        found = dimension_check(checked_payload(result.program), dimensions)
    except UnreadableExpression:
        return [where.finding(CHECK_FAILED, name, _UNREADABLE_MESSAGE)]
    if found.unresolved:
        return [where.finding(PARAMETERS_UNRESOLVED_READ, name, _UNRESOLVED_MESSAGE, _UNRESOLVED_ACTION)]
    if found.mismatch is not None:
        left, right = (_names(side) for side in found.mismatch)
        message = f"the condition compares, adds or subtracts values of different dimensions: {left} against {right}"
        return [where.finding(PARAMETERS_DIMENSION_MISMATCH, name, message)]
    return _Checked(name, result.program, found.read)


def _names(side: tuple[str, ...]) -> str:
    return ", ".join(side) if side else _COMPUTED_NAME


def _activation(parameters: Mapping[str, ParameterSpec]) -> dict[str, object] | Unknown:
    """The scope's activation: each parameter as its record states it, with each quantity in its canonical unit."""
    canonical: dict[str, object] = {}
    for name, spec in parameters.items():
        value = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
        for quantity in _QUANTITIES:
            converted = to_canonical(getattr(spec, quantity).root, where=f"parameter {name}'s {quantity}")
            if isinstance(converted, Unknown):
                return converted
            value[quantity] = converted.model_dump(mode="json", by_alias=True, exclude_none=True)
        canonical[name] = value
    return {"part": {"parameters": canonical}}


def _evaluated(
    host: CelHost,
    where: _Where,
    parameters: Mapping[str, ParameterSpec],
    checked: list[_Checked],
    rules: Mapping[str, ParameterRule],
) -> list[Finding]:
    activation = _activation(parameters)
    if isinstance(activation, Unknown):
        return [where.finding(EVAL_UNKNOWN, rule.name, activation.message) for rule in checked]
    findings: list[Finding] = []
    for rule in checked:
        findings.extend(_outcome(host, where, rule, activation, rules[rule.name].message))
    return findings


def _outcome(
    host: CelHost, where: _Where, rule: _Checked, activation: Mapping[str, object], message: str
) -> list[Finding]:
    program = host.program(DESIGN_PARAMETERS_SCOPE, rule.program)
    try:
        evaluation = host.eval(program, activation)
    except EvalRefused:
        return [where.finding(EVAL_UNKNOWN, rule.name, _ACTIVATION_MESSAGE)]
    if evaluation.unknown is not None:
        return [where.finding(EVAL_UNKNOWN, rule.name, evaluation.unknown.message)]
    if evaluation.value is True:
        return []
    read = ", ".join(rule.read) or "none"
    text = f"{authored_text(message)} (parameters read: {read})"
    return [where.finding(PARAMETERS_RULE_FAILED, rule.name, text)]
