# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a flow load gives (design-v8.7 section 5, Flow graph; spec 001, data-model.md, "In-process entities"): the
loaded flow, or its issues.

These types cross no process boundary, so ADR-0017 doesn't apply to them. Whatever of them leaves the process goes
through a contract: a `LoadIssue` becomes a `Common.Finding`, and the flow itself is the generated `FlowFile`
model of `contracts/project/flow.tsp`, the one schema of flow.toml.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from benchhand_contracts import Finding
from benchhand_contracts.models.cel import bundle_schema
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.project.flow_schema import FlowFile

from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.record.finding import Severity

RulesBundle = bundle_schema.RulesBundle

__all__ = [
    "CheckedExpression",
    "FlowFile",
    "FlowLoad",
    "LoadIssue",
    "LoadedFlow",
    "RuleListKind",
    "RulesBundle",
    "VerifiedRuleList",
]


@dataclass(frozen=True)
class LoadIssue:
    """One reason a flow doesn't load.

    `file` is relative to the project folder. `pointer` is the JSON pointer of the value in that file. `line` and
    `column` are 1-based, and None only for an issue about the whole load. `caret` marks the column: spaces, then
    `^`. `excerpt` is the one source line of a condition, showing only the condition's own text with the content of
    each string and bytes literal elided; every other character is a space, and it is None for any other value,
    whose text a finding never carries (spec 001, FR-064)."""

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
    """A condition of the flow, checked once at load: its pointer in flow.toml, its slot and the checked program."""

    pointer: str
    slot: ScopeSlot
    program: object


@dataclass(frozen=True)
class VerifiedRuleList:
    """A rule list of the flow whose bundle spec 002's host judged valid (002, FR-024 and FR-039): the exact
    source bytes the host verified, and their bundle.

    Only the host builds one, after its bundle checks. The engine runs no list without one (FR-005)."""

    kind: RuleListKind
    source: bytes
    bundle: RulesBundle


@dataclass(frozen=True)
class LoadedFlow:
    """A flow that loaded with no issue: the validated `FlowFile`, with the stages and transitions the shipped flow
    gave when flow.toml has none, and the checked program of every condition, by its pointer in the flow's
    own text (`/transitions/<n>/when/<m>/cel`). Built once by `load_flow`."""

    flow: FlowFile
    expressions: tuple[CheckedExpression, ...]
    shipped: bool
    """Whether the stages and transitions are the shipped flow's, because flow.toml has no `[[stages]]`."""
    _programs: Mapping[str, object] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        programs = {expression.pointer: expression.program for expression in self.expressions}
        object.__setattr__(self, "_programs", MappingProxyType(programs))

    def program(self, pointer: str) -> object:
        """The checked program of the condition at `pointer`. A condition the loader didn't check has none, and is a
        KeyError: it is never evaluated from its text (fail closed)."""
        return self._programs[pointer]


@dataclass(frozen=True)
class FlowLoad:
    """What one load gives: the loaded flow when there is no issue, else every issue, in file order."""

    flow: LoadedFlow | None
    issues: tuple[LoadIssue, ...]

    def findings(self) -> list[Finding]:
        """Every issue as a blocking finding."""
        return [issue.finding() for issue in self.issues]
