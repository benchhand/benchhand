# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow loader (design-v8.7 section 5, Flow graph; M2.13; spec 001, FR-003 and FR-004).

`load_flow` takes the bytes of flow.toml and reports every independent issue in one pass, each with its path in
the file, its line, its column and a caret. Text that isn't TOML gives one structural finding with its position and
its checks stop there. Every other failure leaves the rest of the file checked: a value that breaks the contract of
`contracts/project/flow.tsp`, a duplicate stage id, a transition to a stage the flow doesn't have, a condition that
doesn't compile against the `flow.condition` scope, a `[rules]` entry whose file is missing, and a check-list
entry that names no registry check (`check.unknown_id`, C-01).

A flow.toml without `[[stages]]` takes the stages and transitions of the shipped flow, `flow/data/flow.toml`,
which is checked the same way. Every condition is advisory: the loader gives each one its checked program and
nothing in the flow refuses on a condition.

The loader opens no file. Its caller reads flow.toml, and says whether a rule list's file exists (`rule_exists`),
so a confined read wraps it without a change here. The bytes meet the size bound before any parse, and one load
reports at most its issue bound (spec 001, FR-063, `flow/limits.py`). It checks conditions with a `FlowCel`, spec
002's typed host (`flow/cel.py`); without one the load is refused (constitution V).
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.project.flow_schema import FlowFile, FlowFileStage

from benchhand_core.cel.findings import (
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
)
from benchhand_core.config.lines import KeyPath, Position, key_positions, locate
from benchhand_core.flow.cel import CelCheck, CelIssue, CelUnavailableError, FlowCel, ScopeSlot
from benchhand_core.flow.definition import CheckedExpression, FlowLoad, LoadedFlow, LoadIssue
from benchhand_core.flow.findings import (
    CEL_UNAVAILABLE,
    CONTRACT,
    DUPLICATE_STAGE,
    EXPRESSION,
    NOT_BOOLEAN,
    RULE_FILE_MISSING,
    TRANSITION_UNKNOWN_STAGE,
    TRANSITIONS_WITHOUT_STAGES,
)
from benchhand_core.flow.limits import FlowLimits, bounded_excerpt, capped, limits_in_force, over_byte_bound
from benchhand_core.flow.literals import MASK, scan
from benchhand_core.flow.source import string_offsets
from benchhand_core.project.load import FLOW, FLOW_FILE, key_path
from benchhand_core.project.toml import SAVE_INVALID, parse_toml
from benchhand_core.record.finding import pointer as json_pointer
from benchhand_core.record.formats import MAX_TEXT_BYTES

CHECK_UNKNOWN_ID = "check.unknown_id"
"""A check-list entry that names no registry check (design-v8.7 section 2, C-01). The code belongs to the check
registry's namespace, so `codes/check_registry.py` registers it and the flow catalogue doesn't."""
FLOW_SCHEMA = FLOW.schema_id
"""The one schema of flow.toml, `contracts/project/flow.tsp`."""
CONDITION_SLOT = ScopeSlot.flow_condition
SHIPPED_FILE = "flow.toml"
"""The shipped flow's name in `flow/data/`."""
_MILESTONES = ("save", "build", "release")
_NOT_TOML_MESSAGE = "this file isn't valid TOML, so nothing else in it is checked"
_CEL_UNAVAILABLE_MESSAGE = (
    "no CEL checker of record is available, so the flow's conditions can't be checked and the flow doesn't load: "
    "spec 002's host adapter checks them"
)
_ISSUE_MESSAGES = {
    PRESENCE_UNGUARDED: "this condition reads an optional fact that no has() guard protects",
    PRESENCE_HAS_ON_REQUIRED: "this condition has() a fact that is always present",
    PRESENCE_DYNAMIC_RECEIVER: "this condition reads a field of a value whose presence is unknown",
}
_EXPRESSION_MESSAGE = "this condition doesn't check against the flow.condition scope"


def _caret(position: Position | None) -> str:
    return "" if position is None else " " * (position.column - 1) + "^"


@dataclass(frozen=True)
class _Document:
    """One parsed TOML file of the flow: its name, its text, its data and where each key is."""

    file: str
    text: str
    data: dict[str, Any]
    positions: dict[KeyPath, Position]
    _starts: list[int] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        starts = [0, *(index + 1 for index, char in enumerate(self.text) if char == "\n")]
        object.__setattr__(self, "_starts", starts)

    def issue(self, code: str, parts: KeyPath, message: str) -> LoadIssue:
        """An issue about the value at `parts`, at the deepest key of it that the file names; the issue doesn't
        carry the value's text."""
        position = locate(self.positions, parts)
        line, column = (None, None) if position is None else (position.line, position.column)
        return LoadIssue(code, self.file, json_pointer(*parts), line, column, None, _caret(position), message)

    def at_line(self, parts: KeyPath) -> int | None:
        position = locate(self.positions, parts)
        return None if position is None else position.line

    def offset_position(self, offset: int) -> Position:
        """The 1-based line and column of the text's `offset`."""
        line = max(sum(1 for start in self._starts if start <= offset), 1)
        return Position(line, offset - self._starts[line - 1] + 1)

    def value_offsets(self, parts: KeyPath) -> list[int] | None:
        """The offset in the text of each character of the string value at `parts`; None when the key has no
        position or the scan of the string isn't sure."""
        position = self.positions.get(parts)
        if position is None:
            return None
        key_start = self._starts[position.line - 1] + position.column - 1
        return string_offsets(self.text, key_start, _value_of(self.data, parts))

    def expression_issue(self, code: str, parts: KeyPath, index: int, message: str) -> LoadIssue:
        """An issue at character `index` of the condition at `parts`, with the condition's source line as its
        excerpt, each literal's content elided (FR-064). The excerpt is left out when the literal scan is unsure
        of a literal's bounds, or the string's own scan is."""
        offsets = self.value_offsets(parts)
        text = _value_of(self.data, parts)
        if offsets is None or not offsets or not isinstance(text, str):
            return self.issue(code, parts, message)
        position = self.offset_position(offsets[min(index, len(offsets) - 1)])
        scanned = scan(text)
        excerpt = self._excerpt(position.line, offsets, text, scanned.masked) if scanned.certain else None
        return LoadIssue(
            code,
            self.file,
            json_pointer(*parts),
            position.line,
            position.column,
            excerpt,
            _caret(position),
            message,
        )

    def _excerpt(self, line: int, offsets: list[int], text: str, masked: frozenset[int]) -> str | None:
        """The source line `line` as far as it is the condition: every other character is a space, and each
        character at an index of the condition in `masked` is elided."""
        start = self._starts[line - 1]
        source = self.text[start : self._starts[line] - 1 if line < len(self._starts) else len(self.text)]
        shown = [" "] * len(source)
        found = False
        for index, offset in enumerate(offsets):
            column = offset - start
            if 0 <= column < len(source):
                shown[column] = MASK if index in masked else source[column]
                found = found or not text[index].isspace()
        return "".join(shown).rstrip() if found else None


def _value_of(data: Any, parts: KeyPath) -> Any:
    node = data
    for step in parts:
        try:
            node = node[step]
        except (KeyError, IndexError, TypeError):
            return None
    return node


def _structural(file: str, finding: Finding) -> LoadIssue:
    """The one issue of a file that isn't TOML: the parser's own position, under fixed text that says nothing of
    the file."""
    position = None if finding.line is None else Position(finding.line, finding.column or 1)
    return LoadIssue(
        finding.code, file, "", finding.line, finding.column, None, _caret(position), _NOT_TOML_MESSAGE
    )


def _parse(file: str, raw: bytes) -> tuple[_Document | None, list[LoadIssue]]:
    if len(raw) > MAX_TEXT_BYTES:
        return None, [over_byte_bound(file)]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        message = "this file isn't UTF-8 text, so nothing else in it is checked"
        prefix = raw[: error.start].decode("utf-8")
        position = Position(prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1]) + 1)
        return None, [
            LoadIssue(SAVE_INVALID, file, "", position.line, position.column, None, _caret(position), message)
        ]
    parsed = parse_toml(file, text)
    if isinstance(parsed, Finding):
        return None, [_structural(file, parsed)]
    return _Document(file, text, parsed, key_positions(text)), []


def _contract_issues(document: _Document) -> list[LoadIssue]:
    issues = []
    for violation in violations(FLOW_SCHEMA, document.data):
        parts = key_path(document.data, violation.pointer)
        lacks = f": it lacks {violation.missing}" if violation.missing else ""
        issues.append(document.issue(CONTRACT, parts, f"this value breaks its contract{lacks}"))
    return issues


def _entries(data: Any, name: str) -> Iterator[tuple[int, dict[str, Any]]]:
    items = data.get(name) if isinstance(data, dict) else None
    if isinstance(items, list):
        yield from ((index, item) for index, item in enumerate(items) if isinstance(item, dict))


def _stage_ids(document: _Document) -> tuple[set[str], list[LoadIssue]]:
    """The stage ids the flow declares, and one issue for each stage that repeats an earlier id."""
    first: dict[str, int] = {}
    issues = []
    for index, stage in _entries(document.data, "stages"):
        stage_id = stage.get("id")
        if not isinstance(stage_id, str):
            continue
        if stage_id in first:
            line = document.at_line(("stages", first[stage_id], "id"))
            message = f"another stage has this id, at line {line}"
            issues.append(document.issue(DUPLICATE_STAGE, ("stages", index, "id"), message))
        else:
            first[stage_id] = index
    return set(first), issues


def _transition_stages(document: _Document, stages: set[str]) -> list[LoadIssue]:
    """Each end of each transition names a stage of the flow."""
    issues = []
    for index, transition in _entries(document.data, "transitions"):
        for end in ("from", "to"):
            name = transition.get(end)
            if isinstance(name, str) and name not in stages:
                message = f"this transition's {end} names a stage the flow doesn't declare"
                issues.append(document.issue(TRANSITION_UNKNOWN_STAGE, ("transitions", index, end), message))
    return issues


def _graph_issues(document: _Document) -> list[LoadIssue]:
    stages, issues = _stage_ids(document)
    return [*issues, *_transition_stages(document, stages)]


def read_stages(file: str, raw: bytes) -> tuple[FlowFileStage, ...] | None:
    """The stages of the flow at `file`, from its bytes, held to the bound, the contract and the graph checks but
    with no condition checked, so no CEL host is needed: what a reader of the stages' own fields takes, such as
    flow.guide's fragments. None when the bytes break any of those or the flow has no `[[stages]]`."""
    document, issues = _parse(file, raw)
    if document is None or issues or "stages" not in document.data:
        return None
    if _contract_issues(document) or _graph_issues(document):
        return None
    return tuple(FlowFile.model_validate(document.data).stages or ())


def _offset(text: str, line: int, column: int) -> int:
    lines = text.split("\n")
    return sum(len(before) + 1 for before in lines[: line - 1]) + column - 1


def _condition_issue(document: _Document, parts: KeyPath, text: str, issue: CelIssue) -> LoadIssue:
    """The load issue of one issue the checker found in a condition: the presence lint's code when it refused it
    (FR-031), and `flow.load.expression_invalid` otherwise, under fixed text that carries none of the checker's."""
    code = issue.code if issue.code in _ISSUE_MESSAGES else EXPRESSION
    message = _ISSUE_MESSAGES.get(code, _EXPRESSION_MESSAGE)
    return document.expression_issue(code, parts, _offset(text, issue.line, issue.column), message)


def _first_expression_issue(issues: list[LoadIssue]) -> list[LoadIssue]:
    """Each presence finding, and only the first of the other issues of one condition: the rest follow from it, and
    a condition that doesn't check gives one finding."""
    others = sorted(
        (issue for issue in issues if issue.code == EXPRESSION),
        key=lambda issue: (issue.line or 0, issue.column or 0),
    )
    return [issue for issue in issues if issue.code != EXPRESSION] + others[:1]


def _checked(document: _Document, parts: KeyPath, text: str, result: CelCheck) -> list[LoadIssue]:
    """The issues of one condition's check: each the checker found, an output that isn't bool, or no program with no
    issue, which is refused too (fail closed)."""
    if result.issues:
        return _first_expression_issue(
            [_condition_issue(document, parts, text, issue) for issue in result.issues]
        )
    if result.output_type not in (None, "bool"):
        return [document.expression_issue(NOT_BOOLEAN, parts, 0, "this condition doesn't give bool")]
    if result.program is None:
        message = "the checker gave no checked program for this condition"
        return [document.expression_issue(EXPRESSION, parts, 0, message)]
    return []


def _conditions(document: _Document) -> Iterator[tuple[KeyPath, str]]:
    for index, transition in _entries(document.data, "transitions"):
        for position, condition in _entries(transition, "when"):
            text = condition.get("cel")
            if isinstance(text, str):
                yield ("transitions", index, "when", position, "cel"), text


def _condition_checks(cel: FlowCel, document: _Document) -> tuple[list[CheckedExpression], list[LoadIssue]]:
    """Every condition of the flow, checked once against the `flow.condition` scope into its checked program."""
    checked: list[CheckedExpression] = []
    issues: list[LoadIssue] = []
    for parts, text in _conditions(document):
        result = cel.check(CONDITION_SLOT, text)
        found = _checked(document, parts, text, result)
        issues.extend(found)
        if not found:
            checked.append(CheckedExpression(json_pointer(*parts), CONDITION_SLOT, result.program))
    return checked, issues


def _rule_files(document: _Document, rule_exists: Callable[[str], bool]) -> list[LoadIssue]:
    """Each `[rules.<name>]` entry's file exists (its bundle is the rule-list loader's: flow/project_lists.py)."""
    rules = document.data.get("rules")
    issues = []
    for name, entry in rules.items() if isinstance(rules, dict) else ():
        path = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(path, str) and not rule_exists(path):
            message = "this rule list's file doesn't exist, so a condition can't read its output"
            issues.append(document.issue(RULE_FILE_MISSING, ("rules", name, "path"), message))
    return issues


def _known(entry: str, checks: Collection[str]) -> bool:
    """Whether `entry` names a registry check: its id, or `<process>.*` for a process the registry has checks of."""
    if entry.endswith(".*"):
        prefix = entry[:-1]
        return any(check.startswith(prefix) for check in checks)
    return entry in checks


def _check_lists(document: _Document, checks: Collection[str]) -> list[LoadIssue]:
    """Each entry of the save, build and release lists names a check of the registry (C-01): a misspelling is a
    finding here, never a check that silently never runs."""
    issues = []
    for milestone in _MILESTONES:
        listed = _value_of(document.data, (milestone, "checks"))
        for index, entry in enumerate(listed if isinstance(listed, list) else []):
            if isinstance(entry, str) and not _known(entry, checks):
                message = f"this {milestone} check is no check of the registry"
                issues.append(document.issue(CHECK_UNKNOWN_ID, (milestone, "checks", index), message))
    return issues


def _without_stages(document: _Document) -> list[LoadIssue]:
    """Transitions need the stages they connect: a file with `[[transitions]]` and no `[[stages]]` takes the
    shipped stages and transitions whole, so its own transitions would be dropped without a word."""
    if "stages" in document.data or "transitions" not in document.data:
        return []
    message = "a flow without [[stages]] takes the shipped transitions, so give its own [[stages]] too"
    return [document.issue(TRANSITIONS_WITHOUT_STAGES, ("transitions", 0), message)]


def _in_file_order(
    issues: Iterable[LoadIssue], file: str, limits: FlowLimits | None
) -> tuple[LoadIssue, ...]:
    """The issues in file order, each excerpt cut to `flow.excerpt_max_chars`, and at most `flow.max_issues` of
    them (`limits`, the bounds in force for the call when None)."""
    bounds = limits or limits_in_force()
    ordered = sorted(
        issues, key=lambda issue: (issue.file != file, issue.file, issue.line or 0, issue.column or 0)
    )
    cut = [bounded_excerpt(issue, bounds) if issue.excerpt is not None else issue for issue in ordered]
    return capped(tuple(cut), file, bounds)


@functools.cache
def shipped_source() -> bytes:
    """The bytes of the shipped flow, `flow/data/flow.toml`."""
    return files("benchhand_core.flow").joinpath("data", SHIPPED_FILE).read_bytes()


def shipped_folder() -> Path:
    """The folder of the shipped flow, which its guides and rule lists sit in."""
    return Path(str(files("benchhand_core.flow") / "data"))


def _shipped_graph(cel: FlowCel) -> tuple[_Document | None, list[CheckedExpression], list[LoadIssue]]:
    document, issues = _parse(f"flow/data/{SHIPPED_FILE}", shipped_source())
    if document is None:
        return None, [], issues
    checked, found = _condition_checks(cel, document)
    return document, checked, [*issues, *_contract_issues(document), *_graph_issues(document), *found]


def _own_checks(
    document: _Document,
    cel: FlowCel,
    checks: Collection[str],
    rule_exists: Callable[[str], bool],
) -> tuple[list[CheckedExpression], list[LoadIssue]]:
    """What the flow.toml checks of its own: its contract, its graph when it has one, its conditions, its rule
    files and its check lists. Each reads the document alone, so each reports whatever another check finds."""
    own_graph = "stages" in document.data
    checked, found = _condition_checks(cel, document) if own_graph else ([], [])
    issues = [
        *_contract_issues(document),
        *(_graph_issues(document) if own_graph else []),
        *_without_stages(document),
        *found,
        *_rule_files(document, rule_exists),
        *_check_lists(document, checks),
    ]
    return checked, issues


def load_flow(
    source: bytes,
    *,
    cel: FlowCel,
    checks: Collection[str],
    rule_exists: Callable[[str], bool],
    limits: FlowLimits | None = None,
) -> FlowLoad:
    """Load flow.toml from its bytes, checking its conditions with `cel`, its check lists against `checks`, the
    registry's check ids (a process's checks as `<process>.*`), and each rule list's file with `rule_exists`. Every
    issue is reported, up to `limits.max_issues`, and the flow loads only when there is none. Bytes over the fixed
    text-read cap give their one `flow.load.limit_exceeded` issue and are not parsed.

    A flow.toml without `[[stages]]` takes the shipped stages and transitions, checked the same way. A `cel` that
    is unavailable refuses the load with one `flow.load.cel_unavailable` issue."""
    file = FLOW_FILE
    document, issues = _parse(file, bytes(source))
    if document is None:
        return FlowLoad(None, _in_file_order(issues, file, limits))
    try:
        checked, found = _own_checks(document, cel, checks, rule_exists)
        shipped = "stages" not in document.data
        shipped_document, shipped_checked, shipped_issues = _shipped_graph(cel) if shipped else (None, [], [])
    except CelUnavailableError:
        return FlowLoad(
            None, (LoadIssue(CEL_UNAVAILABLE, file, "", None, None, None, "", _CEL_UNAVAILABLE_MESSAGE),)
        )
    issues = [*issues, *found, *shipped_issues]
    if issues:
        return FlowLoad(None, _in_file_order(issues, file, limits))
    data = _effective(document, shipped_document)
    return FlowLoad(
        LoadedFlow(FlowFile.model_validate(data), tuple([*checked, *shipped_checked]), shipped), ()
    )


def _effective(document: _Document, shipped: _Document | None) -> dict[str, Any]:
    """The flow's data: the file's own, with the shipped flow's stages and transitions when it has no stages."""
    if shipped is None:
        return document.data
    return {**document.data, "stages": shipped.data["stages"], "transitions": shipped.data["transitions"]}
