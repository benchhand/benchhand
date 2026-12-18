# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow loader (spec 001, FR-003 to FR-005; research R4 to R6).

`load_flow` takes the bytes of flow.yaml and the rule lists spec 002's host verified, and reports every
independent issue in one pass, each with its path in the file, its line, its column and a caret. Text that can't
be composed into YAML nodes gives one structural finding with its line, and its checks stop there. A key given
twice is refused, and every part of the file that the repeat doesn't make ambiguous is still checked.

The loader opens no file. Its caller reads flow.yaml, so confined reads (FR-062, bead `bhn-sbmn`) wrap the read
without a change here. The bytes it is given meet the size and depth bounds before any YAML parse, and one load
reports at most its issue bound (FR-063, `flow/limits.py`). A rule list is read from the exact bytes the host
verified, never from a second read (FR-005).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple, get_args

import yaml
from benchhand_contracts import ContractViolation, violations
from benchhand_contracts.models.flow import flow_schema
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.policy.contribution_schema import PolicyGateRequirements
from benchhand_contracts.models.record.common_schema import Stage
from pydantic import BaseModel

from benchhand_core.cel.findings import (
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
)
from benchhand_core.flow.cel import (
    CelCheck,
    CelHostUnavailable,
    CelIssue,
    CelUnavailableError,
    FlowCel,
    ScopeSlot,
)
from benchhand_core.flow.definition import (
    CheckedExpression,
    Contribution,
    ContributionSource,
    Flow,
    FlowLoad,
    LoadedFlow,
    LoadIssue,
    PolicyContribution,
    RuleListKind,
    VerifiedRuleList,
)
from benchhand_core.flow.expected import FULL_SWEEP, PINNED_CHECK_IDS, pinned_evidence, same_value
from benchhand_core.flow.expressions import FoundExpression, standalone_expressions
from benchhand_core.flow.findings import (
    ASKS_USER_MISSING,
    BUNDLE_UNVERIFIED,
    CEL_UNAVAILABLE,
    CHECK_EVIDENCE_REMAPPED,
    CHECK_UNKNOWN,
    COMMITMENT_KIND,
    COMMITMENT_MOVED,
    COMMITMENT_NOT_ASKING,
    COMMITMENT_UNBOUND,
    COMMITMENT_UNDECLARED_GATE,
    COMMITMENTS_MISSING,
    CONTRACT,
    CONTRIBUTION_LAST_CHOICE,
    CONTRIBUTION_NO_STEP,
    CONTRIBUTION_UNDECLARED_GATE,
    DUPLICATE_GATE,
    DUPLICATE_KEY,
    EXPRESSION,
    FREEZE_EDGE_STAGED,
    FULL_SWEEP_REMAPPED,
    LIMIT_EXCEEDED,
    LOAD_FIDELITY_NONE,
    NOT_BOOLEAN,
    OPTIONAL_PHASE_STAGES,
    PHASE_MISSING_STAGE,
    PHASE_REPEATED_STAGE,
    RESERVED_ROOT,
    ROUTE_ACTIVITY_UNDECLARED,
    SWEEP_RULE_MISSING,
    UNDECLARED_GATE,
    UNKNOWN_SLOT,
)
from benchhand_core.flow.limits import DEFAULT_LIMITS, FlowLimits, bounded_excerpt, capped, file_bound
from benchhand_core.flow.literals import scan
from benchhand_core.flow.locate import DuplicateKey, Location, YamlLocator, compose, unique_keys_data
from benchhand_core.record.contracts import shown_location
from benchhand_core.record.errors import RecordReadError
from benchhand_core.record.finding import pointer as json_pointer
from benchhand_core.record.formats import FormatError, TooLarge, line_column, parse_yaml

FLOW_FILE = "flow.yaml"
FLOW_SCHEMA = "https://benchhand.github.io/benchhand/contracts/flow/flow.schema.json"
RULES_SCHEMA = "https://benchhand.github.io/benchhand/contracts/flow/rules.schema.json"
RULE_LIST_FILE = f"{RULES_SCHEMA}#/$defs/RuleListFile"
_PROJECT_PATH = (
    "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json#/$defs/ProjectPath"
)
CONTRIBUTION_SCHEMA = "https://benchhand.github.io/benchhand/contracts/policy/contribution.schema.json"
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
# A repeated key in a phase's stage list, the only part of the phases that stage coverage reads.
_PHASE_STAGES = re.compile(r"/phases/\d+/stages(/.*)?")

# The slot of each standalone expression, by the top-level field of flow.yaml it is under (ScopeSlot's standalone
# values). An expression under any other field is a slot this loader doesn't know, and is refused.
SLOTS: Mapping[str, ScopeSlot] = {
    "gates": ScopeSlot.gate_requirement,
    "edges": ScopeSlot.edge_guard,
    "void_scope": ScopeSlot.void_scope,
    "stage_checks": ScopeSlot.stage_check,
    "reapproval_scope": ScopeSlot.approval_scope_selector,
}

# STUB(bhn-fl87): this matches the literal by its spelling. A literal whose escapes spell "none", such as
# "\x6eone", needs the CEL tokenizer of spec 002's host adapter to recognise its value.
_LITERAL_NONE = re.compile(r"""\s*[rR]?("{3}|'{3}|"|')none\1\s*""")
# Each kind's no-match value (spec 001, FR-006; docs/contract/policy.md, "Provider contributions"): a list kind
# gives the empty list, dispatch "unknown" and fidelity "none". A contributed list's last output is decided by
# its CEL value, evaluated once by the host's checker, never by its spelling.
_NO_MATCH_TEXT: Mapping[RuleListKind, str] = {
    RuleListKind.checks_by_iteration: "[]",
    RuleListKind.dispatch: '"unknown"',
    RuleListKind.fidelity: '"none"',
    RuleListKind.rigor: "[]",
}


def _gate_steps() -> Mapping[str, frozenset[str]]:
    """The steps each gate kind has, read from the generated gate models (ADR-0017): the `requires` fields of
    each model of flow.yaml's gate union, by the kind that model fixes."""
    steps = {}
    for model in (flow_schema.FlowSingleHumanGate, flow_schema.FlowStagedGate):
        (kind,) = get_args(model.model_fields["kind"].annotation)
        requires = model.model_fields["requires"].annotation
        if not (isinstance(requires, type) and issubclass(requires, BaseModel)):
            raise TypeError(f"the {kind} gate's requires is no model")
        steps[kind] = frozenset(requires.model_fields)
    return steps


_GATE_STEPS = _gate_steps()


# The strict loader states the line of the key it refuses as "line N: …" (record/formats.py).


def _caret(location: Location | None) -> str:
    return "" if location is None else " " * (location.column - 1) + "^"


def _under(at: str, pointers: Iterable[str]) -> bool:
    return any(at == pointer or at.startswith(pointer + "/") for pointer in pointers)


@dataclass
class _Document:
    """One parsed YAML file of the flow: its name, its data, where each value is, and the pointers of the keys
    given twice, whose values are ambiguous."""

    file: str
    data: Any
    locator: YamlLocator
    ambiguous: tuple[str, ...] = ()
    # Exact pointers (DuplicateKey.pointer), which escape ~ and /, so equality and a "/"-bounded prefix match the
    # path tuples. Accepted gap (S19 r3): a lone-surrogate key cuts a finding's pointer at its parent, so an error
    # under that key's ambiguous value reads as clear. That needs a crafted file.
    readings: tuple[Any, ...] = ()
    """For a file with repeated keys, each way of reading it with every repeated key set (`YamlLocator.readings`)."""

    def clear(self, at: str) -> bool:
        """Whether the value at `at` is outside every ambiguous value."""
        return not _under(at, self.ambiguous)

    def issue(self, code: str, at: str, message: str) -> LoadIssue:
        """An issue about the value at `at`, whose text the issue doesn't carry."""
        location = self.locator.at(at)
        return LoadIssue(code, self.file, at, location.line, location.column, None, _caret(location), message)

    def expression_issue(self, code: str, found: FoundExpression, offset: int, message: str) -> LoadIssue:
        """An issue at `offset` in a standalone expression, with the expression's source line as its excerpt, each
        literal's content elided (FR-064). The excerpt is left out when the literal scan is unsure of a literal's
        bounds. The message is fixed text: it carries none of the checker's text (FR-064)."""
        location = self.locator.at_offset(found.pointer, offset)
        scanned = scan(found.text)
        excerpt = (
            self.locator.excerpt(found.pointer, location.line, scanned.masked) if scanned.certain else None
        )
        return LoadIssue(
            code, self.file, found.pointer, location.line, location.column, excerpt, _caret(location), message
        )


def _issue(code: str, file: str, location: Location | None, message: str) -> LoadIssue:
    line, column = (None, None) if location is None else (location.line, location.column)
    return LoadIssue(code, file, "", line, column, None, _caret(location), message)


def _duplicate_issue(file: str, found: DuplicateKey) -> LoadIssue:
    return LoadIssue(
        DUPLICATE_KEY,
        file,
        json_pointer(*found.parts),
        found.location.line,
        found.location.column,
        None,
        _caret(found.location),
        "this file gives this key twice in one mapping",
    )


def _unreadable(file: str, error: RecordReadError, message: str) -> LoadIssue:
    """The issue of spec 008's read-error finding (FR-042): its code and where it says the file breaks, under the
    loader's fixed `message`, which says nothing of the file."""
    location = None if error.line is None else Location(error.line, error.column or 1)
    return _issue(error.code, file, location, message)


def _not_yaml(file: str, error: FormatError) -> list[LoadIssue]:
    message = "this file can't be read as YAML, so nothing else in it is checked"
    return [_unreadable(file, RecordReadError.from_format(file, error), message)]


def _with_duplicates(
    file: str, schema_id: str, text: str, error: FormatError
) -> tuple[_Document | None, list[LoadIssue]]:
    """A file the strict loader refused: when it composes and only repeated keys broke it, its data without any
    value of a repeated key, so validation never reads one; else its one structural finding."""
    try:
        root = compose(text)
        locator = YamlLocator(text, root)
        duplicates = locator.duplicates
        data = unique_keys_data(root) if duplicates else None
    except (yaml.YAMLError, FormatError, ValueError, TypeError, RecursionError):
        return None, _not_yaml(file, error)
    if not duplicates:
        return None, _not_yaml(file, error)
    issues = [_duplicate_issue(file, found) for found in duplicates]
    ambiguous = tuple(found.pointer for found in duplicates)
    return _Document(file, data, locator, ambiguous, tuple(locator.readings(data))), issues


def _parse(file: str, schema_id: str, raw: bytes) -> tuple[_Document | None, list[LoadIssue]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        message = "this file isn't UTF-8 text, so nothing else in it is checked"
        valid_prefix = raw[: error.start].decode("utf-8")
        line, column = line_column(valid_prefix, len(valid_prefix))
        return None, [_unreadable(file, RecordReadError(file, message, line=line, column=column), message)]
    try:
        data = parse_yaml(text)
    except TooLarge:
        message = "this file is past a fixed YAML bound (bytes, depth or aliases), so it isn't parsed"
        return None, [_issue(LIMIT_EXCEEDED, file, None, message)]
    except FormatError as error:
        return _with_duplicates(file, schema_id, text, error)
    return _Document(file, data, YamlLocator(text, compose(text))), []


def _confirmed(document: _Document, schema_id: str) -> Callable[[ContractViolation], bool]:
    # A file with repeated keys is validated without their values. Leaving a value out can break the object that
    # held it, as a gate without its stage fits no gate kind, so a violation counts only when some reading of the
    # file with every repeated key set gives it too.
    if not document.readings:
        return lambda _: True
    seen = {
        (violation.pointer, violation.schema_path)
        for reading in document.readings
        for violation in violations(schema_id, reading)
    }
    return lambda violation: (violation.pointer, violation.schema_path) in seen


def _contract_issues(document: _Document, schema_id: str) -> list[LoadIssue]:
    issues = []
    confirmed = _confirmed(document, schema_id)
    for violation in violations(schema_id, document.data):
        lacking = (
            violation.pointer + json_pointer(violation.missing) if violation.missing else violation.pointer
        )
        if not (document.clear(violation.pointer) and document.clear(lacking) and confirmed(violation)):
            continue  # about a repeated key's values, which were left out
        rule = shown_location(violation.schema_path) or "its contract"
        lacks = f": it lacks {violation.missing}" if violation.missing else ""
        location = document.locator.at(violation.pointer)
        issues.append(
            LoadIssue(
                CONTRACT,
                document.file,
                violation.pointer,
                location.line,
                location.column,
                None,
                _caret(location),
                f"this value breaks {rule}{lacks}",
            )
        )
    return issues


def _entries(data: Any, name: str) -> list[tuple[int, dict[str, Any]]]:
    items = data.get(name) if isinstance(data, dict) else None
    return (
        [(index, item) for index, item in enumerate(items) if isinstance(item, dict)]
        if isinstance(items, list)
        else []
    )


def _declared_gates(document: _Document) -> set[str]:
    return {gate["id"] for _, gate in _entries(document.data, "gates") if isinstance(gate.get("id"), str)}


def _gate_ids(document: _Document) -> list[LoadIssue]:
    first: dict[str, int] = {}
    issues = []
    for index, gate in _entries(document.data, "gates"):
        gate_id = gate.get("id")
        if not isinstance(gate_id, str):
            continue
        at = json_pointer("gates", index, "id")
        if gate_id in first:
            line = document.locator.at(json_pointer("gates", first[gate_id], "id")).line
            issues.append(document.issue(DUPLICATE_GATE, at, f"another gate has this id, at line {line}"))
        else:
            first[gate_id] = index
    return issues


def _edge_gates(document: _Document) -> list[LoadIssue]:
    declared = _declared_gates(document)
    return [
        document.issue(
            UNDECLARED_GATE,
            json_pointer("edges", index, "gate"),
            "this edge names a gate the flow doesn't declare",
        )
        for index, edge in _entries(document.data, "edges")
        if isinstance(edge.get("gate"), str) and edge["gate"] not in declared
    ]


def _settled(document: _Document, at: str) -> bool:
    """Whether the value at `at` holds no ambiguous value and sits in none, so a check may read all of it."""
    return document.clear(at) and not any(pointer.startswith(at + "/") for pointer in document.ambiguous)


def _field(data: Any, name: str) -> Any:
    return data.get(name) if isinstance(data, dict) else None


def _listed_stages(phase: dict[str, Any]) -> list[tuple[int, str]]:
    """The stages a phase lists, by position, leaving out any value the stage enum doesn't have."""
    listed = phase.get("stages")
    known = {stage.value for stage in Stage}
    return [
        (position, stage)
        for position, stage in enumerate(listed if isinstance(listed, list) else [])
        if isinstance(stage, str) and stage in known
    ]


def _optional_phase_stages(document: _Document, index: int, phase: dict[str, Any]) -> list[LoadIssue]:
    """Each stage an optional phase lists. An optional phase, such as Make and test, covers no stage (FR-066): the
    project switches it on, and no stage shows it."""
    if phase.get("optional") is not True:
        return []
    message = "an optional phase covers no stage; this stage belongs in a phase that isn't optional"
    return [
        document.issue(OPTIONAL_PHASE_STAGES, json_pointer("phases", index, "stages", position), message)
        for position, _ in _listed_stages(phase)
    ]


def _phases(document: _Document) -> list[LoadIssue]:
    """Every stage in exactly one phase, and none in an optional phase (FR-066). A stage in two phases is refused at
    its second listing. A repeated key stops the check only when it is the phases key itself or in a phase's stage
    list, which coverage reads."""
    if _field(document.data, "phases") is None or not document.clear(json_pointer("phases")):
        return []
    if any(_PHASE_STAGES.fullmatch(pointer) for pointer in document.ambiguous):
        return []
    owner: dict[str, int] = {}
    issues = []
    for index, phase in _entries(document.data, "phases"):
        issues.extend(_optional_phase_stages(document, index, phase))
        for position, stage in _listed_stages(phase):
            first = owner.setdefault(stage, index)
            if first != index:
                line = document.locator.at(json_pointer("phases", first)).line
                at = json_pointer("phases", index, "stages", position)
                message = f"the phase at line {line} has this stage too"
                issues.append(document.issue(PHASE_REPEATED_STAGE, at, message))
    message = "this stage sits in no phase, and a flow with phases puts every stage in exactly one"
    issues.extend(
        document.issue(PHASE_MISSING_STAGE, json_pointer("stages", stage.value), message)
        for stage in Stage
        if stage.value not in owner
    )
    return issues


def _commitment_gates(document: _Document) -> list[LoadIssue]:
    """Each commitment on its own gate, which the flow declares (FR-068); and a flow with phases has all four."""
    commitments = _field(document.data, "commitments")
    if commitments is None:
        hybrid = _field(document.data, "phases") is not None and document.clear(json_pointer("commitments"))
        message = "a flow with phases names the gate of each of the four commitments, and this one has none"
        return [document.issue(COMMITMENTS_MISSING, json_pointer("phases"), message)] if hybrid else []
    declared = _declared_gates(document)
    issues = []
    for kind, expected in COMMITMENT_GATES.items():
        gate = _field(_field(commitments, kind), "gate")
        if not isinstance(gate, str):
            continue  # the contract's issue
        at = json_pointer("commitments", kind, "gate")
        if gate != expected:
            message = f"the {kind} commitment is on another gate than {expected}, and no profile moves it"
            issues.append(document.issue(COMMITMENT_MOVED, at, message))
        if gate not in declared:
            message = f"the {kind} commitment names a gate the flow doesn't declare"
            issues.append(document.issue(COMMITMENT_UNDECLARED_GATE, at, message))
    return issues


def _gate_binding_issues(
    document: _Document, kind: str, gate_id: str, binding: CommitmentBinding
) -> list[LoadIssue]:
    """The commitment's gate closes the stage the commitment is made at, and is of the commitment's gate kind."""
    found = next(
        ((index, gate) for index, gate in _entries(document.data, "gates") if gate.get("id") == gate_id), None
    )
    if found is None:
        return []
    gate_index, gate = found
    issues = []
    at = json_pointer("gates", gate_index, "stage")
    if gate.get("stage") != binding.stage.value and document.clear(at):
        message = f"the {kind} commitment's gate closes another stage than {binding.stage.value}"
        issues.append(document.issue(COMMITMENT_UNBOUND, at, message))
    at = json_pointer("gates", gate_index, "kind")
    if gate.get("kind") != binding.gate_kind and document.clear(at):
        message = f"the {kind} commitment's gate is of another kind than {binding.gate_kind}"
        issues.append(document.issue(COMMITMENT_KIND, at, message))
    return issues


def _edge_clear(document: _Document, index: int) -> bool:
    """Whether the edge's from, to and gate, all the binding checks read of it, hold no repeated key."""
    return all(document.clear(json_pointer("edges", index, key)) for key in ("from", "to", "gate"))


def _crossing_edges(document: _Document, boundary: int) -> tuple[list[tuple[int, dict[str, Any]]], bool]:
    """The edges that cross forward from the stage at `boundary`, or one before it, past it; and whether every edge
    could be read, with no repeated key in what the check reads of it."""
    order = {stage.value: index for index, stage in enumerate(Stage)}
    crossing = []
    readable = True
    for index, edge in _entries(document.data, "edges"):
        if not _edge_clear(document, index):
            readable = False
            continue
        start, end = edge.get("from"), edge.get("to")
        if isinstance(start, str) and isinstance(end, str) and start in order and end in order:
            if order[start] <= boundary < order[end]:
                crossing.append((index, edge))
    return crossing, readable


def _edge_binding_issues(document: _Document, kind: str, gate_id: str, stage: Stage) -> list[LoadIssue]:
    """Some edge crosses past the commitment's stage, and each that does passes through its gate."""
    crossing, readable = _crossing_edges(document, list(Stage).index(stage))
    if not crossing:
        message = f"no edge leaves {stage.value} through the {kind} commitment's gate, so the commitment guards nothing"
        at = json_pointer("commitments", kind, "gate")
        return [document.issue(COMMITMENT_UNBOUND, at, message)] if readable else []
    message = f"this edge passes the {kind} commitment at {stage.value} without going through its gate"
    return [
        document.issue(
            COMMITMENT_UNBOUND,
            json_pointer("edges", index, "gate") if "gate" in edge else json_pointer("edges", index),
            message,
        )
        for index, edge in crossing
        if edge.get("gate") != gate_id
    ]


def _off_edge_issues(document: _Document, kind: str, gate_id: str) -> list[LoadIssue]:
    """The release step's gate sits on no edge, in either direction (FR-057)."""
    message = f"the {kind} commitment's gate is the release step, which sits on no edge"
    return [
        document.issue(COMMITMENT_UNBOUND, json_pointer("edges", index, "gate"), message)
        for index, edge in _entries(document.data, "edges")
        if edge.get("gate") == gate_id and _edge_clear(document, index)
    ]


def _commitment_bindings(document: _Document) -> list[LoadIssue]:
    """Each commitment's gate closes its stage, is of its kind, and guards the transition the commitment protects
    (FR-027, FR-068): a commitment can't be gone round by an edge that its gate doesn't guard. A repeated edges key
    makes every edge ambiguous, so the edge checks report nothing."""
    commitments = _field(document.data, "commitments")
    declared = _declared_gates(document)
    edges_clear = document.clear(json_pointer("edges"))
    issues = []
    for kind, binding in COMMITMENT_BINDINGS.items():
        gate_id = _field(_field(commitments, kind), "gate")
        if not isinstance(gate_id, str) or gate_id not in declared:
            continue  # no commitments, the contract's issue, or an undeclared gate
        issues.extend(_gate_binding_issues(document, kind, gate_id, binding))
        if not edges_clear:
            continue
        if binding.after is None:
            issues.extend(_off_edge_issues(document, kind, gate_id))
        else:
            issues.extend(_edge_binding_issues(document, kind, gate_id, binding.stage))
    return issues


def _commitment_gate_ids(document: _Document) -> set[str]:
    """The gates whose human step makes a commitment: the four of FR-068, and any other a commitment names."""
    commitments = _field(document.data, "commitments")
    named = (_field(_field(commitments, kind), "gate") for kind in COMMITMENT_GATES)
    return {*COMMITMENT_GATES.values(), *(gate for gate in named if isinstance(gate, str))}


def _asks_user(document: _Document) -> list[LoadIssue]:
    """A commitment gate's human step asks the user (FR-027, FR-074), and a flow with phases says, on every human
    step, whether it asks."""
    committing = _commitment_gate_ids(document)
    hybrid = _field(document.data, "phases") is not None
    issues = []
    for index, gate in _entries(document.data, "gates"):
        at = json_pointer("gates", index, "asks_user")
        gate_id = gate.get("id")
        if gate.get("asks_user") is False and isinstance(gate_id, str) and gate_id in committing:
            message = "a commitment gate's human step asks the user, and no profile makes it agent-owned"
            issues.append(document.issue(COMMITMENT_NOT_ASKING, at, message))
        elif hybrid and "asks_user" not in gate and document.clear(at):
            message = "a flow with phases says whether each human step asks the user, and this gate doesn't"
            issues.append(document.issue(ASKS_USER_MISSING, json_pointer("gates", index), message))
    return issues


# The activation field a staged gate's human step must read (spec 001, FR-016).
_SWEEP_FIELD = "full_check.sweep.unproved_intervals"


def _sweep_rule(document: _Document) -> list[LoadIssue]:
    """A staged gate's human step has a requirement that reads the full sweep's unproved between-sample intervals, so
    no loadable flow approves a version whose sweep left any unproved without a decision accepting them (FR-016)."""
    issues = []
    for index, gate in _entries(document.data, "gates"):
        at = json_pointer("gates", index, "requires", "human")
        human = _field(_field(gate, "requires"), "human")
        if (
            gate.get("kind") != Kind.provisional_full_human.value
            or not isinstance(human, list)
            or not document.clear(at)
        ):
            continue
        if not any(isinstance(text, str) and _SWEEP_FIELD in text for text in human):
            message = (
                "a staged gate's human step reads full_check.sweep.unproved_intervals, and this one doesn't"
            )
            issues.append(document.issue(SWEEP_RULE_MISSING, at, message))
    return issues


def _freeze_edge_gate(document: _Document) -> list[LoadIssue]:
    """The design freeze edge goes through no staged gate: its freeze check reads the listing a single human gate's
    step shows, which a staged gate's provisional step has none of (FR-061). A flow with commitments binds the
    freeze gate's kind already (`_commitment_bindings`), so only a flow without them is checked here."""
    if _field(document.data, "commitments") is not None:
        return []
    staged = {
        gate_id
        for _, gate in _entries(document.data, "gates")
        if gate.get("kind") == Kind.provisional_full_human.value
        and isinstance(gate_id := gate.get("id"), str)
    }
    message = "the design freeze edge goes through a staged gate, and only a single human gate may guard it"
    return [  # a gate or an id that isn't a string is the contract's issue
        document.issue(FREEZE_EDGE_STAGED, json_pointer("edges", index, "gate"), message)
        for index, edge in _entries(document.data, "edges")
        if (edge.get("from"), edge.get("to")) == (Stage.design_freeze.value, Stage.release.value)
        and isinstance(gate := edge.get("gate"), str)
        and gate in staged
        and _edge_clear(document, index)
    ]


_NO_STAGE = "stage"
_NO_ROLE = "role"


def _route_activity(document: _Document, activity: str) -> str | None:
    """Why a well-formed route activity names nothing the flow declares (`_NO_STAGE` or `_NO_ROLE`), or None when
    its stage and role exist or a repeated key makes them ambiguous."""
    stage, role = activity.split("/", 1)
    if not document.clear(json_pointer("stages", stage, "guides", role)):
        return None
    guides = _field(_field(_field(document.data, "stages"), stage), "guides")
    if not isinstance(guides, dict):
        return _NO_STAGE
    if role not in guides:
        return _NO_ROLE
    return None


def _finding_routes(document: _Document) -> list[LoadIssue]:
    """Each route's activity names a declared stage and a role that stage's guides declare (FR-070)."""
    issues = []
    for index, route in _entries(document.data, "finding_routes"):
        activity = route.get("activity")
        if not isinstance(activity, str) or violations(FLOW_ACTIVITY, activity):
            continue  # the contract's issue
        reason = _route_activity(document, activity)
        if reason is not None:
            message = (
                "this route's activity names a stage the flow doesn't have"
                if reason == _NO_STAGE
                else "this route's activity names a role its stage's guides don't declare"
            )
            issues.append(
                document.issue(
                    ROUTE_ACTIVITY_UNDECLARED, json_pointer("finding_routes", index, "activity"), message
                )
            )
    return issues


_FULL_SWEEP_REMAPPED_MESSAGE = (
    "the full sweep's evidence is its pinned bundle identity, a motion bundle of the sweep operation, which "
    "requires smoke false and changed_only null, with no other key, and excludes a smoke case, so that no "
    "other check's bundle and no smoke sweep matches it"
)
_CHECK_EVIDENCE_REMAPPED_MESSAGE = (
    "this check's evidence is its pinned bundle identity, which a profile can't remap, so that no other "
    "check's bundle stands in for it"
)


def _check_evidence(document: _Document) -> list[LoadIssue]:
    """Each check_evidence entry of a pinned check is that check's pinned bundle identity, with the same keys and
    values of the same types, so no profile moves or narrows which bundles count for it (FR-072; spec 001, "Engine
    regressions carried from the replay review"). The engine matches bundles by the pinned identity alone, and an
    entry left out keeps it. Only a contract-valid entry is compared to the pin: an invalid one is the contract's
    issue alone. The full sweep keeps its own code."""
    evidence = _field(document.data, "check_evidence")
    issues = []
    for key, entry in evidence.items() if isinstance(evidence, dict) else ():
        at = json_pointer("check_evidence", key)
        if key not in PINNED_CHECK_IDS or not isinstance(entry, dict) or not _settled(document, at):
            continue  # an unknown check is an issue of _check_ids, and a non-mapping the contract's
        if violations(CHECK_EVIDENCE, entry) or same_value(
            entry, pinned_evidence(key).model_dump(mode="json", exclude_none=True)
        ):
            continue
        if key == FULL_SWEEP:
            issues.append(document.issue(FULL_SWEEP_REMAPPED, at, _FULL_SWEEP_REMAPPED_MESSAGE))
        else:
            issues.append(document.issue(CHECK_EVIDENCE_REMAPPED, at, _CHECK_EVIDENCE_REMAPPED_MESSAGE))
    return issues


def _check_ids(document: _Document) -> list[LoadIssue]:
    """Each check_evidence key is a check id of the pinned checks_by_iteration list (FR-072). The finding's pointer
    doesn't name the key, which is the file's own text."""
    evidence = _field(document.data, "check_evidence")
    issues = []
    for key in evidence if isinstance(evidence, dict) else ():
        raw = json_pointer("check_evidence", key)
        if key in PINNED_CHECK_IDS or not document.clear(raw):
            continue
        location = document.locator.at(raw)
        issues.append(
            LoadIssue(
                CHECK_UNKNOWN,
                document.file,
                json_pointer("check_evidence", key),
                location.line,
                location.column,
                None,
                _caret(location),
                "this check_evidence key is no check id of the pinned checks_by_iteration list",
            )
        )
    return issues


def _offset(text: str, line: int, column: int) -> int:
    lines = text.split("\n")
    return sum(len(before) + 1 for before in lines[: line - 1]) + column - 1


def _checker_issue(
    document: _Document, found: FoundExpression, slot: ScopeSlot, issue: CelIssue
) -> LoadIssue:
    """The load issue of one issue the checker found in a flow expression: spec 002's `cel.presence.unguarded` or
    `cel.presence.has_on_required` when the presence lint refused it (FR-031), and `flow.load.expression_invalid`
    otherwise."""
    offset = _offset(found.text, issue.line, issue.column)
    if issue.code == PRESENCE_UNGUARDED:
        message = f"this {slot.value} expression reads an optional fact that no has() guard protects"
        return document.expression_issue(PRESENCE_UNGUARDED, found, offset, message)
    if issue.code == PRESENCE_HAS_ON_REQUIRED:
        message = f"this {slot.value} expression has() a fact that is always present"
        return document.expression_issue(PRESENCE_HAS_ON_REQUIRED, found, offset, message)
    if issue.code == PRESENCE_DYNAMIC_RECEIVER:
        message = f"this {slot.value} expression reads a field of a value whose presence is unknown"
        return document.expression_issue(PRESENCE_DYNAMIC_RECEIVER, found, offset, message)
    return document.expression_issue(EXPRESSION, found, offset, f"this {slot.value} expression doesn't check")


_CEL_UNAVAILABLE_MESSAGE = (
    "no CEL checker of record is available, so the flow's expressions can't be checked and the flow doesn't "
    "load: spec 002's host adapter checks them"
)


@dataclass
class _Expressions:
    """The standalone expressions of flow.yaml, checked once each against their slot's scope (FR-004)."""

    cel: FlowCel
    checked: list[CheckedExpression] = field(default_factory=list)

    def issues(self, document: _Document) -> list[LoadIssue]:
        issues: list[LoadIssue] = []
        for found in standalone_expressions(FLOW_SCHEMA, document.data):
            slot = SLOTS.get(found.pointer.split("/")[1])
            if not document.clear(found.pointer):
                continue
            if slot is None:
                message = "no slot of the flow takes an expression here"
                issues.append(document.issue(UNKNOWN_SLOT, found.pointer, message))
                continue
            try:
                issues.extend(self._check(document, found, slot))
            except CelUnavailableError:
                return [*issues, _issue(CEL_UNAVAILABLE, document.file, None, _CEL_UNAVAILABLE_MESSAGE)]
        return issues

    def _check(self, document: _Document, found: FoundExpression, slot: ScopeSlot) -> list[LoadIssue]:
        result = self.cel.check(slot, found.text)
        issues = [_checker_issue(document, found, slot, issue) for issue in result.issues]
        if not issues and result.output_type not in (None, "bool"):
            message = f"this {slot.value} expression doesn't give bool"
            issues.append(document.expression_issue(NOT_BOOLEAN, found, 0, message))
        if not issues and result.program is None:
            message = f"the checker gave no checked program for this {slot.value} expression"
            issues.append(document.expression_issue(EXPRESSION, found, 0, message))
        if not issues and result.program is not None:
            self.checked.append(CheckedExpression(found.pointer, slot, result.program))
        return issues


def _rule_file(document: _Document, kind: RuleListKind) -> str | None:
    """The rule-list file flow.yaml names for `kind`, when it is a well-formed rule-list path. A malformed one
    is the contract's issue at /rules/<kind>/file, and the loader uses it for nothing."""
    rules = document.data.get("rules") if isinstance(document.data, dict) else None
    entry = rules.get(kind.value) if isinstance(rules, dict) else None
    file = entry.get("file") if isinstance(entry, dict) else None
    at = json_pointer("rules", kind.value, "file")
    if not isinstance(file, str) or not document.clear(at) or violations(RULE_LIST_FILE, file):
        return None
    return file


def _reserved_root(document: _Document, kind: RuleListKind) -> LoadIssue:
    """The issue for a rule list of the flow in a top-level `provider` folder: a finding about it would read as a
    policy provider's file (`provider_file`), so the list is refused and not admitted."""
    message = (
        f"the {kind.value} rule list's file is in a top-level folder named {PROVIDER_ROOT}, the name findings keep "
        "for a policy provider's files, so it can't be told apart from one: move the file"
    )
    return document.issue(RESERVED_ROOT, json_pointer("rules", kind.value, "file"), message)


def _bound(verified: VerifiedRuleList | None, kind: RuleListKind, file: str) -> bool:
    if verified is None or verified.kind is not kind:
        return False
    rule_list = verified.bundle.rule_list
    return (
        rule_list.kind.value == kind.value
        and rule_list.file == file
        and rule_list.source_sha256 == hashlib.sha256(verified.source).hexdigest()
    )


def _rule_lists(
    document: _Document, verified: Mapping[RuleListKind, VerifiedRuleList]
) -> tuple[dict[RuleListKind, tuple[str, VerifiedRuleList]], list[LoadIssue]]:
    """Each rule list flow.yaml names, with the verified list bound to that file and its bytes (FR-005). A list
    whose bytes are over the fixed text-read cap or YAML depth gives its one `flow.load.limit_exceeded` issue and
    isn't admitted
    (FR-063)."""
    bound: dict[RuleListKind, tuple[str, VerifiedRuleList]] = {}
    issues = []
    for kind in RuleListKind:
        file = _rule_file(document, kind)
        if file is None:
            continue
        if file.split("/", 1)[0] == PROVIDER_ROOT:
            issues.append(_reserved_root(document, kind))
            continue
        rule_list = verified.get(kind)
        if rule_list is not None and _bound(rule_list, kind, file):
            over = file_bound(file, rule_list.source)
            if over is None:
                bound[kind] = (file, rule_list)
            else:
                issues.append(over)
            continue
        message = (
            f"the {kind.value} rule list has no bundle that spec 002's host verified for this file and its bytes, "
            "so it can't run (FR-005): run benchhand rules compile"
        )
        issues.append(document.issue(BUNDLE_UNVERIFIED, json_pointer("rules", kind.value), message))
    return bound, issues


def _none_outputs(document: _Document) -> list[LoadIssue]:
    rule = document.data.get("rule") if isinstance(document.data, dict) else None
    return [
        document.issue(
            LOAD_FIDELITY_NONE,
            json_pointer("rule", "match", index, "output"),
            'this output is the literal "none", the no-match value only a contributed fidelity list may give',
        )
        for index, choice in _entries(rule, "match")
        if isinstance(choice.get("output"), str)
        and document.clear(json_pointer("rule", "match", index, "output"))
        and _LITERAL_NONE.fullmatch(choice["output"])
    ]


def _fidelity(bound: Mapping[RuleListKind, tuple[str, VerifiedRuleList]]) -> list[LoadIssue]:
    # The flow's own fidelity list, read from the bytes its bundle verified, which met the bounds when admitted.
    if RuleListKind.fidelity not in bound:
        return []
    file, rule_list = bound[RuleListKind.fidelity]
    document, issues = _parse(file, RULES_SCHEMA, rule_list.source)
    if document is None:
        return issues
    return [*issues, *_contract_issues(document, RULES_SCHEMA), *_none_outputs(document)]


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


def _no_match_value(cel: FlowCel, kind: RuleListKind, output: str) -> bool:
    """Whether the CEL value of `output` is `kind`'s no-match value. The host's checker checks the output in the
    kind's own scope and asks it for the value of a constant, which needs no activation, so a scope with required
    inputs is no obstacle. An output that reads any name, or that the checker refuses, is no constant and doesn't
    count: the list is refused (fail closed)."""
    slot = ScopeSlot(kind.value)
    result = cel.check(slot, output)
    if result.issues or result.program is None:
        return False
    value = cel.constant(slot, result.program)
    if kind is RuleListKind.dispatch:
        return isinstance(value, str) and value == "unknown"
    if kind is RuleListKind.fidelity:
        return isinstance(value, str) and value == "none"
    return isinstance(value, list | tuple) and not value


def _last_choice(cel: FlowCel, kind: RuleListKind, document: _Document) -> list[LoadIssue]:
    """A contributed list ends in its kind's no-match value, so it passes to the next list (FR-006)."""
    match = _field(_field(document.data, "rule"), "match")
    if not isinstance(match, list) or not match:
        return []  # the contract's issue
    at = json_pointer("rule", "match", len(match) - 1, "output")
    output = _field(match[-1], "output")
    if not isinstance(output, str) or not document.clear(at) or _no_match_value(cel, kind, output):
        return []
    value = _NO_MATCH_TEXT[kind]
    message = f"the last choice of a contributed {kind.value} list doesn't give its no-match value {value} as a constant"
    return [document.issue(CONTRIBUTION_LAST_CHOICE, at, message)]


def _contributed_list(
    cel: FlowCel, contribution: Contribution, kind: RuleListKind, file: str
) -> list[LoadIssue]:
    """One contributed rule list: bound to the file and bytes its bundle verified, within the bounds before any
    parse, a valid list, and ending in its kind's no-match value. A file over a bound is refused, never absent."""
    name = provider_file(contribution.provider, file)
    verified = contribution.rule_lists.get(kind)
    if verified is None or not _bound(verified, kind, file):
        message = (
            f"the {kind.value} rule list of this provider has no bundle that spec 002's host "
            "verified for this file and its bytes, so it can't run (FR-005)"
        )
        return [_issue(BUNDLE_UNVERIFIED, name, None, message)]
    over = file_bound(name, verified.source)
    if over is not None:
        return [over]
    document, issues = _parse(name, RULES_SCHEMA, verified.source)
    if document is None:
        return issues
    contract = _contract_issues(document, RULES_SCHEMA)
    if contract:
        return [*issues, *contract]
    try:
        return [*issues, *_last_choice(cel, kind, document)]
    except CelUnavailableError:
        return [*issues, _issue(CEL_UNAVAILABLE, FLOW_FILE, None, _CEL_UNAVAILABLE_MESSAGE)]


def _contributed_lists(cel: FlowCel, contribution: Contribution) -> list[LoadIssue]:
    rules = contribution.contribution.rules
    named = {
        kind: reference.file
        for kind in RuleListKind
        if rules is not None and (reference := getattr(rules, kind.value)) is not None
    }
    issues = [
        issue for kind, file in named.items() for issue in _contributed_list(cel, contribution, kind, file)
    ]
    for kind in contribution.rule_lists:
        if kind not in named:
            message = f"this provider gives a {kind.value} bundle that its contribution doesn't name"
            issues.append(
                _issue(
                    BUNDLE_UNVERIFIED, provider_file(contribution.provider, contribution.path), None, message
                )
            )
    return issues


def _requirement_issue(code: str, document: _Document, parts: tuple[str, ...], message: str) -> LoadIssue:
    """An issue at `parts` of a contribution file, located in the file."""
    at = json_pointer(*parts)
    location = document.locator.at(at)
    return LoadIssue(
        code,
        document.file,
        at,
        location.line,
        location.column,
        None,
        _caret(location),
        message,
    )


def _contributed_requirements(
    contribution: Contribution, source: _Document, flow: _Document
) -> list[LoadIssue]:
    """Each requirement a contribution adds is for a gate flow.yaml declares and a step that gate has (FR-006)."""
    kinds = {
        gate["id"]: gate.get("kind")
        for _, gate in _entries(flow.data, "gates")
        if isinstance(gate.get("id"), str)
    }
    issues = []
    for gate_id, requirements in (contribution.contribution.gates or {}).items():
        if gate_id not in kinds:
            message = "this contribution gives requirements for a gate the flow doesn't declare"
            issues.append(
                _requirement_issue(CONTRIBUTION_UNDECLARED_GATE, source, ("gates", gate_id), message)
            )
            continue
        steps = _GATE_STEPS.get(str(kinds[gate_id]), frozenset())
        message = "this contribution gives requirements for a step its gate doesn't have"
        issues.extend(
            _requirement_issue(CONTRIBUTION_NO_STEP, source, ("gates", gate_id, step), message)
            for step in PolicyGateRequirements.model_fields
            if getattr(requirements, step) is not None and step not in steps
        )
    return issues


# The fixed text of a contributed requirement that doesn't check. The finding carries none of the checker's text,
# and its excerpt elides each literal's content, as the flow's own expressions' do (FR-064).
_CONTRIBUTED_INVALID = "this contributed gate_requirement expression doesn't check"
_CONTRIBUTED_UNGUARDED = (
    "this contributed gate_requirement expression reads an optional fact that no has() guard protects"
)
_CONTRIBUTED_HAS_ON_REQUIRED = (
    "this contributed gate_requirement expression has() a fact that is always present"
)
_CONTRIBUTED_DYNAMIC_RECEIVER = (
    "this contributed gate_requirement expression reads a field of a value whose presence is unknown"
)
_CONTRIBUTED_NOT_BOOLEAN = "this contributed gate_requirement expression doesn't give bool"
_CONTRIBUTED_NO_PROGRAM = (
    "the checker gave no checked program for this contributed gate_requirement expression"
)


def _requirement_expressions(contribution: Contribution) -> Iterable[tuple[tuple[str | int, ...], str]]:
    """Each gate requirement a contribution gives, with its path in the contribution file, in file order of gate,
    then step, then position."""
    for gate_id, requirements in (contribution.contribution.gates or {}).items():
        for step in PolicyGateRequirements.model_fields:
            for position, expression in enumerate(getattr(requirements, step) or ()):
                yield ("gates", gate_id, step, position), expression.root


def _contributed_issue(issue: Callable[[str, int, str], LoadIssue], text: str, given: CelIssue) -> LoadIssue:
    """The load issue of one issue the checker found in a contributed requirement's text."""
    offset = _offset(text, given.line, given.column)
    if given.code == PRESENCE_UNGUARDED:
        return issue(PRESENCE_UNGUARDED, offset, _CONTRIBUTED_UNGUARDED)
    if given.code == PRESENCE_HAS_ON_REQUIRED:
        return issue(PRESENCE_HAS_ON_REQUIRED, offset, _CONTRIBUTED_HAS_ON_REQUIRED)
    if given.code == PRESENCE_DYNAMIC_RECEIVER:
        return issue(PRESENCE_DYNAMIC_RECEIVER, offset, _CONTRIBUTED_DYNAMIC_RECEIVER)
    return issue(EXPRESSION, offset, _CONTRIBUTED_INVALID)


def _requirement_check(
    source: _Document, parts: tuple[str | int, ...], text: str, result: CelCheck
) -> list[LoadIssue]:
    """The issues of one contributed requirement's check, each a fixed text at its place in the file: an issue the
    checker found, an output that isn't bool, or no program with no issue, which is refused too (fail closed).

    Each is located and excerpted as a flow expression's is: its source line with each literal's content elided,
    or none when the literal scan is unsure, and its caret (FR-004, FR-064). It carries no checker text."""
    found = FoundExpression(json_pointer(*parts), text)

    def issue(code: str, offset: int, message: str) -> LoadIssue:
        return source.expression_issue(code, found, offset, message)

    if result.issues:
        return [_contributed_issue(issue, text, given) for given in result.issues]
    if result.output_type not in (None, "bool"):
        return [issue(NOT_BOOLEAN, 0, _CONTRIBUTED_NOT_BOOLEAN)]
    if result.program is None:
        return [issue(EXPRESSION, 0, _CONTRIBUTED_NO_PROGRAM)]
    return []


def _checked_requirements(
    cel: FlowCel, contribution: Contribution, source: _Document
) -> tuple[tuple[CheckedExpression, ...], list[LoadIssue]]:
    """Each gate requirement a contribution gives, checked once against the gate-requirement scope into its checked
    program, as the flow's own are (FR-004). A requirement that doesn't check refuses the load."""
    checked = []
    issues: list[LoadIssue] = []
    for parts, text in _requirement_expressions(contribution):
        try:
            result = cel.check(ScopeSlot.gate_requirement, text)
        except CelUnavailableError:
            return (), [*issues, _issue(CEL_UNAVAILABLE, FLOW_FILE, None, _CEL_UNAVAILABLE_MESSAGE)]
        found = _requirement_check(source, parts, text, result)
        issues.extend(found)
        if not found:
            checked.append(
                CheckedExpression(json_pointer(*parts), ScopeSlot.gate_requirement, result.program)
            )
    return tuple(checked), issues


def _read_contribution(
    item: ContributionSource,
) -> tuple[Contribution | None, _Document | None, list[LoadIssue]]:
    """The contribution file's bytes, bounded before any parse (FR-063), parsed and validated against the
    contribution contract, then built as the generated model. A refused file gives its issues and no contribution:
    it is never treated as absent."""
    name = provider_file(item.provider, item.path)
    raw = bytes(item.source)
    over = file_bound(name, raw)
    if over is not None:
        return None, None, [over]
    document, issues = _parse(name, CONTRIBUTION_SCHEMA, raw)
    if document is None:
        return None, None, issues
    issues = [*issues, *_contract_issues(document, CONTRIBUTION_SCHEMA)]
    if issues:
        return None, document, issues
    rule_lists = {
        kind: VerifiedRuleList(
            rule_list.kind, bytes(rule_list.source), rule_list.bundle.model_copy(deep=True)
        )
        for kind, rule_list in item.rule_lists.items()
    }
    model = PolicyContribution.model_validate(document.data)
    return Contribution(item.provider, item.version, item.path, model, rule_lists), document, []


def _contribution_issues(
    cel: FlowCel, items: Iterable[ContributionSource], flow: _Document
) -> tuple[tuple[Contribution, ...], list[LoadIssue]]:
    gates_clear = flow.clear(json_pointer("gates"))
    contributions: list[Contribution] = []
    issues: list[LoadIssue] = []
    for item in items:
        contribution, source, found = _read_contribution(item)
        issues.extend(found)
        if contribution is None or source is None:
            continue
        checked, expression_issues = _checked_requirements(cel, contribution, source)
        contributions.append(replace(contribution, expressions=checked))
        issues.extend(expression_issues)
        issues.extend(_contributed_lists(cel, contribution))
        if gates_clear:
            issues.extend(_contributed_requirements(contribution, source, flow))
    return tuple(contributions), issues


def _flow_checks(document: _Document) -> Iterable[LoadIssue]:
    # The checks over flow.yaml alone. Each reads the raw document, so each reports its issues even when another
    # check fails. The last five are the hybrid profile's (spec 001, FR-066 to FR-074).
    checks: tuple[Callable[[_Document], list[LoadIssue]], ...] = (
        lambda flow: _contract_issues(flow, FLOW_SCHEMA),
        _gate_ids,
        _edge_gates,
        _phases,
        _commitment_gates,
        _commitment_bindings,
        _asks_user,
        _sweep_rule,
        _freeze_edge_gate,
        _finding_routes,
        _check_evidence,
        _check_ids,
    )
    for check in checks:
        yield from (issue for issue in check(document) if document.clear(issue.pointer))


def _in_file_order(issues: Iterable[LoadIssue], limits: FlowLimits) -> tuple[LoadIssue, ...]:
    ordered = sorted(
        (bounded_excerpt(issue, limits) for issue in issues),
        key=lambda issue: (issue.file != FLOW_FILE, issue.file, issue.line or 0, issue.column or 0),
    )
    return capped(tuple(ordered), FLOW_FILE, limits)


def load_flow(
    source: bytes,
    *,
    cel: FlowCel | None = None,
    rule_lists: Mapping[RuleListKind, VerifiedRuleList] | None = None,
    contributions: Iterable[ContributionSource] = (),
    limits: FlowLimits = DEFAULT_LIMITS,
) -> FlowLoad:
    """Load flow.yaml from its bytes, checking its expressions with `cel` and taking each rule list it names
    from `rule_lists`, which spec 002's host verified, keyed by kind. Every issue is reported, up to
    `limits.max_issues`, and the flow loads only when there is none. Bytes over the fixed text-read cap or YAML depth
    give their one `flow.load.limit_exceeded` issue and are not parsed.

    `contributions` are the policy providers' contribution files as spec 002's host loaded them (FR-006; research R15):
    each file's raw bytes meet the bounds before the loader parses them. The engine calls no provider. A contributed list that doesn't end in its kind's no-match value, and a
    requirement for a gate the flow doesn't declare or a step its gate lacks, are refused. Each contributed gate
    requirement is checked once into its checked program, as flow.yaml's are (FR-004), and one that doesn't check is
    refused with a fixed finding that quotes none of it (FR-064). `LoadedFlow` holds them
    in ascending provider name.

    Without `cel`, the default `CelHostUnavailable` refuses the load with `flow.load.cel_unavailable`."""
    source = bytes(source)
    over = file_bound(FLOW_FILE, source)
    if over is not None:
        return FlowLoad(None, (over,))
    verified = {
        kind: VerifiedRuleList(
            rule_list.kind, bytes(rule_list.source), rule_list.bundle.model_copy(deep=True)
        )
        for kind, rule_list in (rule_lists or {}).items()
    }
    document, issues = _parse(FLOW_FILE, FLOW_SCHEMA, source)
    if document is None:
        return FlowLoad(None, _in_file_order(issues, limits))
    checker = CelHostUnavailable() if cel is None else cel
    expressions = _Expressions(checker)
    bound, bundle_issues = _rule_lists(document, verified)
    contributed, contribution_issues = _contribution_issues(checker, contributions, document)
    issues = [
        *issues,
        *_flow_checks(document),
        *expressions.issues(document),
        *bundle_issues,
        *_fidelity(bound),
        *contribution_issues,
    ]
    unavailable = [issue for issue in issues if issue.code == CEL_UNAVAILABLE]
    issues = [issue for issue in issues if issue.code != CEL_UNAVAILABLE] + unavailable[:1]
    if issues:
        return FlowLoad(None, _in_file_order(issues, limits))
    loaded_lists = {kind: rule_list for kind, (_, rule_list) in bound.items()}
    loaded = LoadedFlow(
        Flow.model_validate(document.data), tuple(expressions.checked), loaded_lists, contributed
    )
    return FlowLoad(loaded, ())
