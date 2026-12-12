# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a flow load gives (spec 001, data-model.md, "In-process entities"): the loaded flow, or its issues.

These types cross no process boundary, so ADR-0017 doesn't apply to them. Whatever of them leaves the process goes
through a contract: a `LoadIssue` becomes a `Common.Finding`, and the flow itself is the generated `Flow` model.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from benchhand_contracts import Finding
from benchhand_contracts.models.cel import bundle_schema
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.flow import flow_schema
from benchhand_contracts.models.policy import contribution_schema

from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.record.finding import Severity
from benchhand_core.record.finding import pointer as json_pointer

Flow = flow_schema.BenchhandFlowDefinitionFlowYamlProvisional
RulesBundle = bundle_schema.BenchhandCelRulesBundleProvisional
PolicyContribution = contribution_schema.BenchhandPolicyProviderContributionProvisional

__all__ = [
    "CheckedExpression",
    "Contribution",
    "ContributionSource",
    "Flow",
    "FlowLoad",
    "GateRequirement",
    "LoadIssue",
    "LoadedFlow",
    "PolicyContribution",
    "RuleListKind",
    "RulesBundle",
    "VerifiedRuleList",
]


@dataclass(frozen=True)
class LoadIssue:
    """One reason a flow doesn't load (FR-003, FR-004).

    `file` is relative to the folder of flow.yaml. `pointer` is the JSON pointer of the value in that file, with
    each key written as the file spells it, and a key that can't be written as I-JSON ending the pointer at its
    object. `line` and `column` are 1-based, and None only for an issue
    about the whole load. `excerpt` is the one source line of a standalone expression, showing only the
    expression's own text with the content of each string and bytes literal elided; every other character is a
    space, and it is None for any other value, whose text a finding never carries (FR-064). `caret` marks the
    column under it."""

    code: str
    file: str
    pointer: str
    line: int | None
    column: int | None
    excerpt: str | None
    caret: str
    message: str

    def finding(self) -> Finding:
        """The issue as a blocking finding. The finding has no field for an excerpt, so an excerpt and its caret
        follow the message, one line each."""
        message = self.message if self.excerpt is None else f"{self.message}\n{self.excerpt}\n{self.caret}"
        fields: dict[str, object] = {
            "code": self.code,
            "severity": Severity.error,
            "path": self.file,
            "pointer": self.pointer,
            "message": message,
        }
        if self.line is not None:
            fields["line"] = self.line
        if self.column is not None:
            fields["column"] = self.column
        return Finding.model_validate(fields)


@dataclass(frozen=True)
class CheckedExpression:
    """A standalone expression of the flow, checked once at load: its pointer in flow.yaml, its slot and the
    checked program."""

    pointer: str
    slot: ScopeSlot
    program: object


@dataclass(frozen=True)
class GateRequirement:
    """One requirement of a gate step. `provider` is the policy provider that contributed it, None for flow.yaml's
    own. `pointer` is its JSON pointer in flow.yaml or in the provider's contribution file. `program` is the checked
    program the loader gave it (FR-004), which its evaluation runs: a requirement is never evaluated from its text."""

    provider: str | None
    pointer: str
    expression: str
    program: object = field(compare=False, repr=False)


@dataclass(frozen=True)
class _StepRequirements:
    """One gate step's requirements from one source, taken once when the flow or contribution is built: each
    expression with its checked program, and the pointer of the first one with none."""

    requirements: tuple[GateRequirement, ...]
    unchecked: str | None

    def checked(self) -> tuple[GateRequirement, ...]:
        """The requirements; a KeyError, before any is evaluated, when one has no checked program (fail closed)."""
        if self.unchecked is not None:
            raise KeyError(self.unchecked)
        return self.requirements


def _programs(expressions: Iterable[CheckedExpression]) -> dict[str, object]:
    programs: dict[str, object] = {}
    for expression in expressions:
        programs.setdefault(expression.pointer, expression.program)
    return programs


def _step(
    provider: str | None, texts: Iterable[tuple[str, str]], programs: Mapping[str, object]
) -> _StepRequirements:
    """The requirements of `texts`, each (pointer, expression), bound to the program checked at its pointer."""
    requirements = []
    unchecked = None
    for pointer, text in texts:
        if pointer in programs:
            requirements.append(GateRequirement(provider, pointer, text, programs[pointer]))
        elif unchecked is None:
            unchecked = pointer
    return _StepRequirements(tuple(requirements), unchecked)


@dataclass(frozen=True)
class VerifiedRuleList:
    """A rule list of the flow whose bundle spec 002's host judged valid (002, FR-024 and FR-039): the exact
    source bytes the host verified, and their bundle.

    Only the host builds one, after its bundle checks. The loader takes it only for the file flow.yaml names,
    with the bundle's `rule_list.file`, kind and `source_sha256` matching that file and these bytes, and reads
    the list from these bytes. The engine runs no list without one (FR-005)."""

    kind: RuleListKind
    source: bytes
    bundle: RulesBundle


@dataclass(frozen=True)
class ContributionSource:
    """What spec 002's host gives `load_flow` for one policy provider (002, FR-039; spec 001, FR-006, research
    R15): the provider's name and version, the raw bytes of its contribution file with the file's path relative to
    the provider's root, and the verified bundle of each rule list the file names. The loader bounds and parses
    the bytes itself (FR-063), so no bound can be skipped by handing over a parsed model. The engine calls no
    provider."""

    provider: str
    version: str
    path: str
    source: bytes
    rule_lists: Mapping[RuleListKind, VerifiedRuleList]


@dataclass(frozen=True)
class Contribution:
    """One policy provider's contribution as `load_flow` accepted it: its name and version, the path of its
    contribution file relative to the provider's root, the `PolicyContribution` model the loader parsed from that
    file, the verified bundle of each rule list the model names, and the checked program of each gate requirement
    the model gives (FR-004), by its JSON pointer in the contribution file (`/gates/<gate>/<step>/<position>`).

    Each gate requirement's expression and program are bound together when the contribution is built, so a later
    change to the model can't make a requirement run another's program (`requirements`)."""

    provider: str
    version: str
    path: str
    contribution: PolicyContribution
    rule_lists: Mapping[RuleListKind, VerifiedRuleList]
    expressions: tuple[CheckedExpression, ...] = ()
    _steps: Mapping[tuple[str, str], _StepRequirements] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "rule_lists", MappingProxyType(dict(self.rule_lists)))
        object.__setattr__(self, "expressions", tuple(self.expressions))
        programs = _programs(self.expressions)
        steps = {}
        for gate, given in (self.contribution.gates or {}).items():
            for step in type(given).model_fields:
                expressions = getattr(given, step) or ()
                texts = [
                    (json_pointer("gates", gate, step, position), expression.root)
                    for position, expression in enumerate(expressions)
                ]
                steps[(gate, step)] = _step(self.provider, texts, programs)
        object.__setattr__(self, "_steps", MappingProxyType(steps))

    def requirements(self, gate: str, step: str) -> tuple[GateRequirement, ...]:
        """The requirements this contribution adds to `step` of `gate`, as they were when it was built, each with
        its checked program; none when it adds none. A KeyError when one has no checked program."""
        found = self._steps.get((gate, step))
        return () if found is None else found.checked()

    def program(self, pointer: str) -> object:
        """The checked program of the gate requirement at `pointer` in the contribution file. A requirement the
        loader didn't check has none, and is a KeyError: it is never evaluated from its text (fail closed)."""
        for expression in self.expressions:
            if expression.pointer == pointer:
                return expression.program
        raise KeyError(pointer)


def _provider(contribution: Contribution) -> str:
    return contribution.provider


@dataclass(frozen=True)
class LoadedFlow:
    """A flow that loaded with no issue: the validated model, the checked program of every standalone
    expression, the verified bundle of each rule list, and the provider contributions in ascending provider
    name. Built once by `load_flow`. Each gate requirement's expression and program are bound together when it is
    built, so a later change to the model can't make a requirement run another's program (`requirements`)."""

    flow: Flow
    expressions: tuple[CheckedExpression, ...]
    rule_lists: Mapping[RuleListKind, VerifiedRuleList]
    contributions: tuple[Contribution, ...] = ()
    _steps: Mapping[tuple[str, str], _StepRequirements] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "rule_lists", MappingProxyType(dict(self.rule_lists)))
        object.__setattr__(self, "contributions", tuple(sorted(self.contributions, key=_provider)))
        programs = _programs(self.expressions)
        steps: dict[tuple[str, str], _StepRequirements] = {}
        for index, gate in enumerate(self.flow.gates):
            for step in type(gate.requires).model_fields:
                expressions = getattr(gate.requires, step)
                if expressions is None or (gate.id, step) in steps:
                    continue
                texts = [
                    (json_pointer("gates", index, "requires", step, position), expression.root)
                    for position, expression in enumerate(expressions)
                ]
                steps[(gate.id, step)] = _step(None, texts, programs)
        object.__setattr__(self, "_steps", MappingProxyType(steps))

    def requirements(self, gate: str, step: str) -> tuple[GateRequirement, ...]:
        """flow.yaml's own requirements of `step` of `gate`, as they were when the flow was built, each with its
        checked program. A KeyError for a gate the flow doesn't declare or a step it lacks, and when one has no
        checked program."""
        found = self._steps.get((gate, step))
        if found is None:
            raise KeyError(step if any(declared == gate for declared, _ in self._steps) else gate)
        return found.checked()

    def program(self, pointer: str) -> object:
        """The checked program of the standalone expression at `pointer` in flow.yaml."""
        for expression in self.expressions:
            if expression.pointer == pointer:
                return expression.program
        raise KeyError(pointer)


@dataclass(frozen=True)
class FlowLoad:
    """What one load gives: the loaded flow when there is no issue, else every issue, in file order."""

    flow: LoadedFlow | None
    issues: tuple[LoadIssue, ...]

    def findings(self) -> list[Finding]:
        """Every issue as a blocking finding."""
        return [issue.finding() for issue in self.issues]
