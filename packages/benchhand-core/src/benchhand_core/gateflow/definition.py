# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a load of the old flow.yaml gives, and the constants of its loader (spec 001, data-model.md, "In-process
entities").

M2.13 moved the flow loader to flow.toml (`flow/loader.py`, `flow/definition.py`). The gate machinery that M5.7e
deletes (`flow/transition.py`, `gates.py`, `policy.py` and the rest of that row of design-v8.7 section 13) still
reads a `LoadedFlow` with gates and edges, so its types and the constants of the YAML loader live here until that
slice deletes them. Nothing kept imports this package. Only the tests of that machinery load a flow.yaml, through
`tests/flow/legacy_loader.py`.

These types cross no process boundary, so ADR-0017 doesn't apply to them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import NamedTuple

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.flow import flow_schema
from benchhand_contracts.models.policy import contribution_schema
from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.definition import (  # noqa: F401 - re-exported for the gate machinery
    CheckedExpression,
    LoadIssue,
    RuleListKind,
    RulesBundle,
    VerifiedRuleList,
)
from benchhand_core.record.finding import pointer as json_pointer

Flow = flow_schema.Flow
PolicyContribution = contribution_schema.PolicyContribution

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


# The constants of the YAML loader, which the gate machinery and the CEL cross-check still read.
FLOW_FILE = "flow.yaml"
FLOW_SCHEMA = "https://benchhand.dev/contracts/flow/flow.schema.json"
RULES_SCHEMA = "https://benchhand.dev/contracts/flow/rules.schema.json"
RULE_LIST_FILE = f"{RULES_SCHEMA}#/$defs/RuleListFile"
_PROJECT_PATH = "https://benchhand.dev/contracts/common/finding.schema.json#/$defs/ProjectPath"
CONTRIBUTION_SCHEMA = "https://benchhand.dev/contracts/policy/contribution.schema.json"
# STUB(bhn-rfso.2): the named root of a provider's files, written as the first segment of a finding's `path`.
PROVIDER_ROOT = "provider"

# Each commitment, by its kind, and the gate whose human step makes it (spec 001, FR-068). No profile drops or moves
# one, and none of these gates may set asks_user false (FR-027, FR-074).
COMMITMENT_GATES: Mapping[str, str] = {
    "brief": "brief",
    "approach": "layout_freeze",
    "freeze": "design_freeze",
    "issue": "release",
}


# How each commitment's gate is bound (FR-027, FR-068): the stage it closes, the stage after it, and its gate kind.
# The transition from `stage` to `after` is what the commitment protects. Every edge that crosses from that stage, or
# one before it, to the next stage or one after it, carries the commitment's gate, so a skip edge can't go round it.
# Issue is the release step of FR-057, on the last stage: its gate sits on no edge. The kinds are those of the hybrid
# example (tests/fixtures/flow/prototype-412b5d9/hybrid-flow.yaml; the brief's is in
# docs/contract/flow-hybrid-delta.md): the approach is the staged layout_freeze step, and the others single steps.
class CommitmentBinding(NamedTuple):
    stage: Stage
    after: Stage | None
    gate_kind: str


COMMITMENT_BINDINGS: Mapping[str, CommitmentBinding] = {
    "brief": CommitmentBinding(Stage.specify, Stage.concept, "single-human"),
    "approach": CommitmentBinding(Stage.layout, Stage.parts, "provisional+full+human"),
    "freeze": CommitmentBinding(Stage.design_freeze, Stage.release, "single-human"),
    "issue": CommitmentBinding(Stage.release, None, "single-human"),
}
FLOW_ACTIVITY = f"{FLOW_SCHEMA}#/$defs/FlowActivity"
CHECK_EVIDENCE = f"{FLOW_SCHEMA}#/$defs/CheckEvidence"
# The slot of each standalone expression, by the top-level field of flow.yaml it is under (ScopeSlot's standalone
# values). An expression under any other field is a slot this loader doesn't know, and is refused.
SLOTS: Mapping[str, ScopeSlot] = {
    "gates": ScopeSlot.gate_requirement,
    "edges": ScopeSlot.edge_guard,
    "void_scope": ScopeSlot.void_scope,
    "stage_checks": ScopeSlot.stage_check,
    "reapproval_scope": ScopeSlot.approval_scope_selector,
}


def provider_file(provider: str, relative: str) -> str:
    """A provider's file as findings name it: the named root `provider`, the provider's name and the file's path
    relative to the provider's root (FR-064).

    Limit: `Finding` has no field for a named root, so a provider's file is `provider/<name>/<rel>` in `path`
    until it has one. A project file can't take that name: the loader refuses a flow's rule list in a top-level
    `provider` folder (`flow.load.reserved_root`), and every record file is under `design/`.

    It never holds a host path. A name the host gives that isn't a plain relative path, such as an absolute path,
    one with a `..` segment or one that starts with `~`, has no provenance the loader can verify: the finding
    leaves the file out and names the provider's root, or the named root alone."""
    # STUB(bhn-rfso.2): spec 008 adds a named root to Finding; until then the root is the first segment of `path`.
    if "/" in provider or not _relative_name(provider):
        return PROVIDER_ROOT
    root = f"{PROVIDER_ROOT}/{provider}"
    return f"{root}/{relative}" if _relative_name(relative) else root


def _relative_name(path: str) -> bool:
    """Whether `path` is a project path that names no host location: not absolute, with no `..` segment, drive
    letter or backslash, and not home-relative (`~`, `~user`)."""
    return not path.startswith("~") and not violations(_PROJECT_PATH, path)
