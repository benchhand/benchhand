# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow loader (spec 001, US2, FR-003 to FR-005, FR-007, FR-063 and FR-064; SC-003): the prototype flow loads
clean on the syntax-only stand-in, each refusal is reported with its path, line, column and caret, all in one pass,
and input over a bound is refused with one finding before it is parsed."""

from __future__ import annotations

import copy
import hashlib
import logging
import re
from dataclasses import replace
from importlib.resources import files
from pathlib import Path, PurePosixPath

import pytest
import yaml
from benchhand_contracts import Finding, schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import FlowCommitments
from benchhand_core.envelope import ResultParts, build
from benchhand_core.flow import expected, limits, loader
from benchhand_core.flow.cel import CelCheck, CelHostUnavailable, CelIssue, CelUnavailableError, ScopeSlot
from benchhand_core.flow.definition import (
    ContributionSource,
    FlowLoad,
    LoadIssue,
    RuleListKind,
    RulesBundle,
    VerifiedRuleList,
)
from benchhand_core.flow.limits import DEFAULT_LIMITS, FlowLimits, file_bound
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordReadError
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH, FormatError, parse_yaml
from cel_expr_python import cel

from .conftest import (
    PROTOTYPE_FLOW,
    SyntaxOnlyCel,
    TypedCel,
    flow_source,
    shipped_rule_lists,
    verified_bundles,
)

SHIPPED_FLOW = files("benchhand_core.flow") / "data"

_BUNDLE = "https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json"
UNREADABLE = "record.unreadable"  # spec 008's read-error finding (FR-035)
SECRET = "hunter2-sensitive"  # gitleaks:allow (a synthetic sensitive literal the findings must never show)


def _seed(folder: Path, file: str, old: str, new: str) -> str:
    """Replace the one occurrence of `old` in `file`, and give the file's new text."""
    path = folder / file
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")
    return text


def _where(text: str, needle: str) -> tuple[int, int]:
    """The 1-based line and column where the one occurrence of `needle` starts."""
    assert text.count(needle) == 1, needle
    before = text[: text.index(needle)]
    return before.count("\n") + 1, len(before) - (before.rfind("\n") + 1) + 1


def _bounded(load: FlowLoad, bounds: FlowLimits = DEFAULT_LIMITS) -> FlowLoad:
    """`load`, once every excerpt it gives and its caret line are within the excerpt bound, the caret line plus one
    for an error at the end of an expression (FR-064). Every load through this module's helpers is checked."""
    for issue in load.issues:
        if issue.excerpt is not None:
            assert len(issue.excerpt) <= bounds.excerpt_max_chars, issue
            assert len(issue.caret) <= min(len(issue.excerpt), bounds.excerpt_max_chars) + 1, issue
        else:
            assert issue.caret == "", issue
    return load


def _load(
    folder: Path,
    rule_lists: dict[RuleListKind, VerifiedRuleList] | None = None,
    cel: SyntaxOnlyCel | None = None,
) -> FlowLoad:
    return _bounded(
        load_flow(
            flow_source(folder),
            cel=SyntaxOnlyCel() if cel is None else cel,
            rule_lists=verified_bundles(folder) if rule_lists is None else rule_lists,
        )
    )


def _codes(load: FlowLoad) -> list[str]:
    assert load.flow is None
    return [issue.code for issue in load.issues]


def _only(load: FlowLoad, code: str) -> LoadIssue:
    assert _codes(load) == [code], load.issues
    return load.issues[0]


def _located(issue: LoadIssue, file: str, pointer: str, at: tuple[int, int]) -> None:
    assert (issue.file, issue.pointer, (issue.line, issue.column)) == (file, pointer, at)
    finding = issue.finding()
    assert (finding.path, finding.pointer, finding.line, finding.column) == (file, pointer, *at)


def test_the_prototype_flow_loads_clean_on_the_stand_in(flow_folder: Path) -> None:
    cel = SyntaxOnlyCel()
    load = _load(flow_folder, cel=cel)
    assert load.issues == ()
    assert load.flow is not None
    assert [gate.id for gate in load.flow.flow.gates][:2] == ["intent", "variant"]
    # Every standalone expression is checked once, against its slot: 42 gate requirements, 5 guards, the VOID scope.
    slots = [slot for slot, _ in cel.checked]
    assert (slots.count(ScopeSlot.gate_requirement), slots.count(ScopeSlot.edge_guard)) == (42, 5)
    assert slots.count(ScopeSlot.void_scope) == 1
    assert len(load.flow.expressions) == len(cel.checked)
    assert load.flow.program("/void_scope") is not None
    assert set(load.flow.rule_lists) == set(RuleListKind)


def test_a_duplicate_key_is_refused_with_its_location(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "    stage: release\n", "    stage: release\n    stage: release\n")
    issue = _only(_load(flow_folder), loader.DUPLICATE_KEY)
    line, _ = _where(text, "    stage: release\n    stage: release\n")
    _located(issue, "flow.yaml", "/gates/3/stage", (line + 1, 5))


def test_a_duplicate_key_that_cannot_be_written_as_i_json_is_refused_at_its_object(flow_folder: Path) -> None:
    pair = '    "\\uD800": a\n    "\\uD800": b\n'
    text = _seed(flow_folder, "flow.yaml", "    stage: release\n", f"    stage: release\n{pair}")
    issue = next(found for found in _load(flow_folder).issues if found.code == loader.DUPLICATE_KEY)
    line, _ = _where(text, pair)
    _located(issue, "flow.yaml", "/gates/3", (line + 1, 5))


def test_a_duplicate_key_that_cannot_be_written_leaves_the_gate_checked_apart_from_it(
    flow_folder: Path,
) -> None:
    pair = '    "\\uD800": a\n    "\\uD800": b\n'
    _seed(flow_folder, "flow.yaml", "    stage: release\n", f"    stage: release\n{pair}")
    _seed(flow_folder, "flow.yaml", "  - id: release\n", "  - id: intent\n")
    issues = _load(flow_folder).issues
    assert loader.DUPLICATE_KEY in [issue.code for issue in issues]
    assert [issue.pointer for issue in issues if issue.code == loader.DUPLICATE_GATE] == ["/gates/3/id"]


def test_a_duplicate_key_leaves_the_rest_of_the_file_checked(flow_folder: Path) -> None:
    _seed(flow_folder, "flow.yaml", "    stage: release\n", "    stage: release\n    stage: release\n")
    _seed(flow_folder, "flow.yaml", "guard: record.use_case.present}", "guard: record.use_case.present &&}")
    text = _seed(flow_folder, "flow.yaml", "gate: variant}", "gate: concept_gate}")
    load = _load(flow_folder)
    assert _codes(load) == [loader.DUPLICATE_KEY, loader.EXPRESSION, loader.UNDECLARED_GATE]
    _located(load.issues[2], "flow.yaml", "/edges/3/gate", _where(text, "concept_gate"))


def test_a_repeated_keys_values_are_left_out_before_validation(flow_folder: Path) -> None:
    # The validator reports a NaN alone, so judging the first value would hide the bad edge.
    _seed(flow_folder, "flow.yaml", "flow_version: 1\n", "flow_version: .nan\nflow_version: 1\n")
    text = _seed(flow_folder, "flow.yaml", "{from: ground, to: intent,", "{from: ground, to: nowhere,")
    load = _load(flow_folder)
    assert _codes(load) == [loader.DUPLICATE_KEY, loader.CONTRACT]
    assert load.issues[0].pointer == "/flow_version"
    _located(load.issues[1], "flow.yaml", "/edges/0/to", _where(text, "nowhere"))


def test_a_repeated_key_the_contract_doesnt_declare_is_named_by_its_real_pointer(flow_folder: Path) -> None:
    key = "note_example-key"
    _seed(flow_folder, "flow.yaml", "flow_version: 1\n", f"flow_version: 1\n{key}: 1\n{key}: 2\n")
    load = _load(flow_folder)
    duplicate = next(issue for issue in load.issues if issue.code == loader.DUPLICATE_KEY)
    assert duplicate.pointer == f"/{key}"


def test_two_gates_with_one_id_are_refused_with_the_second_located(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "  - id: variant\n", "  - id: intent\n")
    _seed(flow_folder, "flow.yaml", "gate: variant}", "gate: intent}")
    issue = _only(_load(flow_folder), loader.DUPLICATE_GATE)
    line, _ = _where(text, "  - id: intent\n    stage: concept")
    _located(issue, "flow.yaml", "/gates/1/id", (line, 9))
    assert "intent" not in issue.message and issue.excerpt is None


def test_a_gate_id_that_isnt_text_is_a_finding_not_a_crash(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "  - id: variant\n", "  - id: [variant]\n")
    load = _load(flow_folder)
    assert set(_codes(load)) == {loader.CONTRACT, loader.UNDECLARED_GATE}
    assert [issue.pointer for issue in load.issues if issue.code == loader.UNDECLARED_GATE] == [
        "/edges/3/gate"
    ]
    assert any(
        issue.line == _where(text, "[variant]")[0] for issue in load.issues if issue.code == loader.CONTRACT
    )


def test_an_edge_naming_an_undeclared_gate_is_refused(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "gate: variant}", "gate: concept_gate}")
    issue = _only(_load(flow_folder), loader.UNDECLARED_GATE)
    _located(issue, "flow.yaml", "/edges/3/gate", _where(text, "concept_gate"))


def test_a_literal_none_output_of_the_flows_fidelity_list_is_refused(flow_folder: Path) -> None:
    text = _seed(flow_folder, "fidelity.celpolicy", """output: '"F0"'""", """output: '"none"'""")
    issue = _only(_load(flow_folder), loader.LOAD_FIDELITY_NONE)
    _located(issue, "fidelity.celpolicy", "/rule/match/3/output", _where(text, """'"none"'"""))


@pytest.mark.xfail(
    reason="STUB(bhn-fl87): telling an escaped literal's value needs the CEL tokenizer of spec 002's host adapter",
    strict=True,
)
def test_an_escaped_literal_none_output_of_the_flows_fidelity_list_is_refused(flow_folder: Path) -> None:
    _seed(flow_folder, "fidelity.celpolicy", """output: '"F0"'""", """output: '"\\x6eone"'""")
    _only(_load(flow_folder), loader.LOAD_FIDELITY_NONE)


def test_the_fidelity_list_is_checked_on_the_bytes_its_bundle_verified(flow_folder: Path) -> None:
    rule_lists = verified_bundles(flow_folder)
    # The file changes after the host verified it: the loader reads the verified bytes, not the file again.
    _seed(flow_folder, "fidelity.celpolicy", """output: '"F0"'""", """output: '"none"'""")
    assert _load(flow_folder, rule_lists).issues == ()
    assert _codes(_load(flow_folder)) == [loader.LOAD_FIDELITY_NONE]


def test_a_guard_syntax_error_and_an_undeclared_gate_are_reported_together(flow_folder: Path) -> None:
    # SC-003: one load reports both, each with its location.
    _seed(flow_folder, "flow.yaml", "guard: record.use_case.present}", "guard: record.use_case.present &&}")
    text = _seed(flow_folder, "flow.yaml", "gate: variant}", "gate: concept_gate}")
    load = _load(flow_folder)
    assert _codes(load) == [loader.EXPRESSION, loader.UNDECLARED_GATE]
    guard, edge = load.issues
    line, column = _where(text, "record.use_case.present &&")
    # cel-expr-python reports the error at the end of the expression, past the `&&`.
    _located(guard, "flow.yaml", "/edges/0/guard", (line, column + len("record.use_case.present &&")))
    _located(edge, "flow.yaml", "/edges/3/gate", _where(text, "concept_gate"))


def test_a_wrong_output_type_and_a_guard_error_are_reported_together(flow_folder: Path) -> None:
    # A typed double stands in for spec 002's checker, which types what the syntax-only stand-in can't.
    text = _seed(flow_folder, "flow.yaml", "- record.frozen.present\n", "- record.made_parts.size()\n")
    _seed(flow_folder, "flow.yaml", "guard: record.bom.reconciled}", "guard: record.bom.reconciled.oops}")
    answers = {
        "record.made_parts.size()": CelCheck((), "int", object()),
        "record.bom.reconciled.oops": CelCheck((CelIssue(1, 22, "undeclared field 'oops'"),), None, None),
    }
    load = _load(flow_folder, cel=TypedCel(answers))
    assert _codes(load) == [loader.NOT_BOOLEAN, loader.EXPRESSION]
    _located(
        load.issues[0], "flow.yaml", "/gates/3/requires/human/1", _where(text, "record.made_parts.size()")
    )
    assert load.issues[1].pointer == "/edges/7/guard"


def test_an_error_in_a_folded_block_scalar_lands_on_its_own_source_line(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "  && has(stage.built_on) &&", "  && has(stage.built_on) & &")
    issue = _only(_load(flow_folder), loader.EXPRESSION)
    line, column = _where(text, "& &")
    assert (issue.pointer, issue.line) == ("/void_scope", line)
    assert issue.excerpt == text.splitlines()[line - 1]
    assert issue.column is not None and column <= issue.column <= column + 2


def test_an_excerpt_shows_only_the_expression_with_its_literals_elided(flow_folder: Path) -> None:
    old = "guard: record.use_case.present}"
    text = _seed(flow_folder, "flow.yaml", old, f'guard: record.use_case.present == "{SECRET}" &&}}')
    issue = _only(_load(flow_folder), loader.EXPRESSION)
    assert issue.excerpt is not None
    line = text.splitlines()[_where(text, SECRET)[0] - 1]
    assert SECRET not in issue.excerpt and "from: ground" not in issue.excerpt
    assert issue.excerpt.strip() == f'record.use_case.present == "{"*" * len(SECRET)}" &&'
    assert issue.excerpt.index("record") == line.index("record")
    message = issue.finding().message
    assert SECRET not in message
    assert message.splitlines()[-2:] == [issue.excerpt, issue.caret]
    assert issue.caret.index("^") == (issue.column or 0) - 1


def test_a_checker_message_never_quotes_a_literal(flow_folder: Path) -> None:
    expression = f'record.use_case.present == "{SECRET}"'
    _seed(flow_folder, "flow.yaml", "guard: record.use_case.present}", f"guard: '{expression}'}}")
    answers = {expression: CelCheck((CelIssue(1, 28, f"no overload for '\"{SECRET}'"),), None, None)}
    issue = _only(_load(flow_folder, cel=TypedCel(answers)), loader.EXPRESSION)
    assert SECRET not in issue.finding().message and "no overload" not in issue.message
    assert issue.message == "this edge_guard expression doesn't check"


def test_a_checker_message_never_quotes_a_later_line_of_a_literal(flow_folder: Path) -> None:
    expression = f'record.use_case.present == """first line\n{SECRET} on the second\n"""'
    block = "from: ground\n    to: intent\n    guard: |-\n      " + expression.replace("\n", "\n      ")
    _seed(flow_folder, "flow.yaml", _EDGE, block)
    for message in (f"unexpected '{SECRET} on the second'", f"near {SECRET} on the second line"):
        answers = {expression: CelCheck((CelIssue(2, 1, message),), None, None)}
        issue = _only(_load(flow_folder, cel=TypedCel(answers)), loader.EXPRESSION)
        assert SECRET not in issue.finding().message and "on the second" not in issue.message
        assert issue.message == "this edge_guard expression doesn't check"


def test_a_checker_message_about_an_expression_without_literals_is_fixed_text(
    flow_folder: Path,
) -> None:
    expression = "record.use_case.present && 1 == 2.5"
    error = _checker_error(expression)
    _seed(flow_folder, "flow.yaml", "guard: record.use_case.present}", f"guard: {expression}}}")
    issue = _only(_load(flow_folder, cel=_CheckerTextCel()), loader.EXPRESSION)
    assert issue.message == "this edge_guard expression doesn't check"
    assert all(line.strip() not in issue.message for line in error.message.splitlines() if line.strip())


def test_an_escaped_quoted_guard_is_located_at_its_start_without_an_excerpt(flow_folder: Path) -> None:
    old = "guard: record.use_case.present}"
    text = _seed(flow_folder, "flow.yaml", old, 'guard: "record.use_case.present == \\"x\\" &&"}')
    issue = _only(_load(flow_folder), loader.EXPRESSION)
    line, column = _where(text, '"record.use_case')
    assert (issue.line, issue.column, issue.excerpt, issue.caret) == (line, column, None, "")


def test_an_issue_without_an_excerpt_carries_no_caret_however_far_right_its_column(flow_folder: Path) -> None:
    padding = "x" * 400
    old = "guard: record.use_case.present}"
    text = _seed(flow_folder, "flow.yaml", old, f'guard: "{padding} == \\"x\\" &&"}}')
    issue = _only(_load(flow_folder), loader.EXPRESSION)
    assert (issue.excerpt, issue.caret) == (None, "")
    assert issue.column is not None and issue.column == _where(text, f'"{padding}')[1]
    assert issue.finding().message == "this edge_guard expression doesn't check"


def test_each_alias_of_a_broken_guard_is_located_where_it_is_written(flow_folder: Path) -> None:
    _seed(
        flow_folder,
        "flow.yaml",
        "guard: record.use_case.present}",
        "guard: &broken record.use_case.present &&}",
    )
    text = _seed(flow_folder, "flow.yaml", "guard: record.bom.reconciled}", "guard: *broken}")
    load = _load(flow_folder)
    assert _codes(load) == [loader.EXPRESSION, loader.EXPRESSION]
    assert [issue.pointer for issue in load.issues] == ["/edges/0/guard", "/edges/7/guard"]
    alias = load.issues[1]
    line, column = _where(text, "*broken")
    assert (alias.line, alias.column, alias.excerpt, alias.caret) == (line, column, None, "")


# FR-064's disclosure cases (bead bhn-zmw6): a synthetic sensitive value sits in non-expression fields beside
# located errors, in a guard's literal and in a decision's approval quote.
CANARY = "SENSITIVE-zmw6-canary"  # gitleaks:allow (a synthetic sensitive value no finding or log may show)
QUOTE = f"Yes, freeze it. {CANARY}-quote"  # gitleaks:allow (the same, as an approval's quote)
SMALL_EXCERPT = 24
_EDGE = "{from: ground, to: intent, guard: record.use_case.present}"
_LONG_GUARD = "record.use_case.present && record.requirements.size() > 0 &&"


def _disclosure_flow(folder: Path) -> str:
    """flow.yaml with the canary as an edge's target, beside that edge's broken guard on the same line, inside a
    broken guard's literal, and as a host path where a rule list's file goes. Each gives a located issue."""
    _seed(
        folder,
        "flow.yaml",
        "guard: record.bom.reconciled}",
        f'guard: record.bom.reconciled == "{CANARY}" &&}}',
    )
    _seed(folder, "flow.yaml", "{file: rigor.celpolicy,", f"{{file: {folder / CANARY}.celpolicy,")
    return _seed(folder, "flow.yaml", _EDGE, f"{{from: ground, to: {CANARY}, guard: {_LONG_GUARD}}}")


def _decision_with_quote(root: Path) -> None:
    """A gate decision in the record whose approval quotes the canary, though its channel, auto, takes no quote:
    the contract refuses the approval that holds the quote."""
    front = (
        "id: DR-099\nkind: gate\ntitle: Layout freeze\ndate: 2026-11-29\nstatus: approved\n"
        "gate: layout_freeze\nstage: layout\nversion: v1\n"
        f"approval: {{channel: auto, by: the user, quote: '{QUOTE}'}}\n"
    )
    path = root / "design" / "decisions" / "DR-099-layout-freeze.md"
    path.write_text(f"---\n{front}---\n\n# Layout freeze\n", encoding="utf-8")


def _disclosure_findings(flow_folder: Path, lamp_arm: Path) -> list[Finding]:
    _disclosure_flow(flow_folder)
    _decision_with_quote(lamp_arm)
    load = _load_with(flow_folder, flow_source(flow_folder))
    assert load.flow is None
    record = read_evaluation_record(lamp_arm)
    assert record.record is None and record.findings
    return [*load.findings(), *record.findings]


def test_finding_paths_not_host_paths(flow_folder: Path, lamp_arm: Path) -> None:
    findings = _disclosure_findings(flow_folder, lamp_arm)
    assert {finding.path for finding in findings} == {"flow.yaml", "design/decisions/DR-099-layout-freeze.md"}
    # A contribution whose path, as the host gives it, is a host path or leaves the provider's root.
    broken = _contribution("acme", gates={"intent": {"human": CANARY}})  # type: ignore[dict-item]
    for given in (
        str(flow_folder / _CONTRIBUTION_FILE),
        f"../{CANARY}.yaml",
        f"~/{CANARY}.yaml",
        f"~{CANARY}/x.yaml",
    ):
        contributed = _load_contributions(flow_folder, replace(broken, path=given)).findings()
        assert {finding.path for finding in contributed} == {"flow.yaml", "provider/acme"}
        findings.extend(contributed)
    # A provider name that is no plain path segment leaves the provider out too: the finding names the root alone.
    for provider in ("~acme", "..", str(flow_folder)):
        contributed = _load_contributions(flow_folder, replace(broken, provider=provider)).findings()
        assert {finding.path for finding in contributed} == {"flow.yaml", "provider"}
        findings.extend(contributed)
    for finding in findings:
        assert finding.host_path is None and finding.path is not None
        assert not PurePosixPath(finding.path).is_absolute() and ".." not in PurePosixPath(finding.path).parts
        assert str(flow_folder.parent) not in finding.message and str(Path.home()) not in finding.message


def test_excerpt_bounds(flow_folder: Path) -> None:
    text = _disclosure_flow(flow_folder)
    load = _load_with(flow_folder, flow_source(flow_folder), FlowLimits(excerpt_max_chars=SMALL_EXCERPT))
    excerpted = [issue for issue in load.issues if issue.excerpt is not None]
    assert [issue.pointer for issue in excerpted] == ["/edges/0/guard", "/edges/7/guard"]
    lines = text.splitlines()
    for issue in excerpted:
        assert issue.excerpt is not None and issue.column is not None and issue.line is not None
        assert "\n" not in issue.excerpt and 0 < len(issue.excerpt) <= SMALL_EXCERPT
        # The caret may stand just after the last character, for an error at the end of the expression.
        assert issue.caret.strip() == "^" and len(issue.caret) <= SMALL_EXCERPT + 1
        # Cut around the column: each character shows the source line's character in its column, a space for text
        # that isn't the expression, or the elision of a literal's content.
        start = issue.column - 1 - issue.caret.index("^")
        source = lines[issue.line - 1]
        assert all(char in (source[start + index], " ", "*") for index, char in enumerate(issue.excerpt))
        assert issue.finding().message.splitlines()[-2:] == [issue.excerpt, issue.caret]
    guard = excerpted[0]
    assert _LONG_GUARD.endswith(guard.excerpt or "-") and len(guard.excerpt or "") >= SMALL_EXCERPT - 1
    # The default bound is 200 characters, to a ceiling of 3,200 (ADR-0024; research R19).
    assert (DEFAULT_LIMITS.excerpt_max_chars, FlowLimits.ceiling("excerpt_max_chars")) == (200, 3200)
    assert FlowLimits(excerpt_max_chars=3200).excerpt_max_chars == 3200
    with pytest.raises(ValueError, match="flow.excerpt_max_chars must be from 1 to 3200"):
        FlowLimits(excerpt_max_chars=3201)
    assert all(len(issue.excerpt or "") <= 200 for issue in _load(flow_folder).issues)


def test_excerpt_omits_sensitive_value(flow_folder: Path, lamp_arm: Path) -> None:
    findings = _disclosure_findings(flow_folder, lamp_arm)
    assert any(finding.pointer == "/edges/0/to" for finding in findings)
    assert any(finding.path == "design/decisions/DR-099-layout-freeze.md" for finding in findings)
    for finding in findings:
        assert CANARY not in finding.message and QUOTE not in finding.message
        assert CANARY not in (finding.pointer or "")


def test_logs_hold_no_source(flow_folder: Path, lamp_arm: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    text = _disclosure_flow(flow_folder)
    broken = text.replace("  dispatch: {file: dispatch.celpolicy", "  dispatch: {file: [")
    with pytest.raises(yaml.YAMLError) as parser:
        yaml.safe_load(broken)
    with pytest.raises(RuntimeError) as checker:
        cel.NewEnv().compile(_LONG_GUARD)
    _decision_with_quote(lamp_arm)
    _load_with(flow_folder, flow_source(flow_folder), cel=_CheckerTextCel())
    assert _codes(_load_with(flow_folder, broken.encode())) == [UNREADABLE]
    read_evaluation_record(lamp_arm)
    logged = "\n".join(
        [record.getMessage() for record in caplog.records]
        + [record.exc_text or "" for record in caplog.records]
    )
    raw = [
        str(parser.value),
        str(checker.value).split("\n", 1)[0],
        CANARY,
        QUOTE,
        _LONG_GUARD,
        "while parsing",
    ]
    assert [fragment for fragment in raw if fragment in logged] == []
    assert [line for line in text.splitlines() if line.strip() and line.strip() in logged] == []


_N = len(CANARY)


@pytest.mark.parametrize(
    ("literal", "elided"),
    [
        (f'"{CANARY}"', '"' + "*" * _N + '"'),
        (f'"x\\" {CANARY}"', '"' + "*" * (_N + 4) + '"'),
        (f'r"\\" == "{CANARY}"', 'r"*" == "' + "*" * _N + '"'),
        (f'"""a"b {CANARY}"""', '"""' + "*" * (_N + 4) + '"""'),
        (f"'''{CANARY}'''", "'''" + "*" * _N + "'''"),
        (f"b'{CANARY}'", "b'" + "*" * _N + "'"),
        (f'rb"{CANARY}\\"', 'rb"' + "*" * (_N + 1) + '"'),
        (f"'\"{CANARY}'", "'" + "*" * (_N + 1) + "'"),
        (f'"é {CANARY}"', '"' + "*" * (_N + 2) + '"'),
        (f'"\\x41\\101\\u00e9{CANARY}"', '"' + "*" * (_N + 14) + '"'),
    ],
    ids=[
        "plain",
        "escaped-quote",
        "raw-backslash",
        "triple",
        "triple-single",
        "bytes",
        "raw-bytes",
        "other-quote",
        "unicode-content",
        "escapes",
    ],
)
def test_cel_excerpt_elides_literal(flow_folder: Path, literal: str, elided: str) -> None:
    expression = f"record.use_case.present && 1 == {literal}"
    error = _checker_error(expression)
    assert CANARY in error.message
    text = _seed(
        flow_folder, "flow.yaml", _EDGE, "from: ground\n    to: intent\n    guard: |-\n      " + expression
    )
    issue = _only(_load(flow_folder, cel=_CheckerTextCel()), loader.EXPRESSION)
    line, start = _where(text, expression)
    column = start + error.column - 1
    assert (issue.line, issue.column) == (line, column)
    assert issue.excerpt is not None
    message = issue.finding().message
    for shown in (issue.excerpt, message):
        assert CANARY not in shown
        assert elided in shown
    assert issue.caret.index("^") == column - 1
    assert issue.excerpt[column - 1] in (text.splitlines()[line - 1][column - 1], "*")
    # The checker's text quotes the literal, so the message carries none of it.
    assert issue.message == "this edge_guard expression doesn't check"


# Expressions whose literal bounds the scan can't be sure of, each with the canary after the place it is unsure of.
_UNSURE = {
    "invalid-escape": f'"{CANARY}\\q"',
    "short-hex-escape": f'"\\x{CANARY}"',
    "bytes-unicode-escape": f'b"\\u0041{CANARY}"',
    "unicode-prefix-before-raw": f'ér"\\" == "{CANARY}"',
    "unknown-prefix-before-raw": f'u"\\" == "{CANARY}"',
    "unknown-raw-prefix": f'ur"\\" == "{CANARY}"',
    "unterminated": f'"{CANARY}',
    "unterminated-triple": f'"""{CANARY}" == 1',
    "multi-line": f'"{CANARY}\n" == " x " + "',
    "backslash-outside": f'1 \\ "{CANARY}"',
    "unicode-outside": f'é == "{CANARY}"',
}


@pytest.mark.parametrize("literal", list(_UNSURE.values()), ids=list(_UNSURE))
def test_cel_literal_bounds_unsure_withhold_excerpt_and_checker_text(
    flow_folder: Path, literal: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    expression = f"record.use_case.present && 1 == {literal}"
    error = _checker_error(expression)
    guard = expression.replace("\n", "\n      ")
    text = _seed(
        flow_folder, "flow.yaml", _EDGE, "from: ground\n    to: intent\n    guard: |-\n      " + guard
    )
    issue = _only(_load(flow_folder, cel=_CheckerTextCel()), loader.EXPRESSION)
    # Located, with the line and column, but with no excerpt, and no checker text in the message.
    assert (
        issue.line == _where(text, guard.split("\n", 1)[0])[0] + error.line - 1 and issue.column is not None
    )
    assert issue.excerpt is None
    message = issue.finding().message
    assert message == "this edge_guard expression doesn't check"
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert CANARY not in message and CANARY not in logged


def test_a_minimum_width_excerpt_at_the_end_of_input_keeps_its_last_character(flow_folder: Path) -> None:
    text = _disclosure_flow(flow_folder)
    load = _load_with(flow_folder, flow_source(flow_folder), FlowLimits(excerpt_max_chars=1))
    guard = next(issue for issue in load.issues if issue.pointer == "/edges/0/guard")
    line = text.splitlines()[(guard.line or 0) - 1]
    # The error is at the end of the expression, the column after its last character.
    assert guard.column == line.index(_LONG_GUARD) + len(_LONG_GUARD) + 1
    assert (guard.excerpt, guard.caret) == ("&", " ^")
    assert guard.finding().message.splitlines()[-2:] == ["&", " ^"]


@pytest.mark.parametrize("width", [DEFAULT_LIMITS.excerpt_max_chars, 1])
def test_trailing_spaces_before_the_end_of_input_dont_pad_the_caret(flow_folder: Path, width: int) -> None:
    # A block-scalar guard keeps its trailing spaces, which the checker's column counts and the excerpt drops.
    padding = " " * (20 * DEFAULT_LIMITS.excerpt_max_chars)
    text = _seed(
        flow_folder,
        "flow.yaml",
        _EDGE,
        f"from: ground\n    to: intent\n    guard: |-\n      {_LONG_GUARD}{padding}",
    )
    load = _load_with(flow_folder, flow_source(flow_folder), FlowLimits(excerpt_max_chars=width))
    guard = _only(load, loader.EXPRESSION)
    line, start = _where(text, _LONG_GUARD + padding)
    # The column stays the absolute one, past the spaces; the caret stands just after the last character shown.
    assert (guard.line, guard.column) == (line, start + len(_LONG_GUARD) + len(padding))
    assert guard.excerpt is not None and guard.excerpt.endswith("&") and len(guard.excerpt) <= width
    assert guard.caret == " " * len(guard.excerpt) + "^"
    assert guard.finding().message.splitlines()[-2:] == [guard.excerpt, guard.caret]


def _checker_error(expression: str) -> CelIssue:
    """cel-expr-python's error for `expression`, with the checker's whole text as its message."""
    with pytest.raises(RuntimeError) as checked:
        cel.NewEnv(variables={"record": cel.Type.DYN}).compile(expression)
    text = str(checked.value)
    found = re.search(r"<input>:(\d+):(\d+): ", text)
    assert found is not None
    return CelIssue(int(found.group(1)), int(found.group(2)), text)


class _CheckerTextCel(SyntaxOnlyCel):
    """The stand-in, giving an expression's error with the checker's whole text as its message, as an adapter
    might pass it on: the lines after the first repeat the source line, literals and all."""

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        checked = super().check(scope, expression)
        return CelCheck((_checker_error(expression),), None, None) if checked.issues else checked


def test_a_gate_whose_kind_matches_no_branch_still_has_its_human_requirements_checked(
    flow_folder: Path,
) -> None:
    _seed(
        flow_folder,
        "flow.yaml",
        "    kind: single-human\n    requires:\n      human:\n        - prev_human_gate.approved\n",
        "    kind: single-humane\n    requires:\n      human:\n        - prev_human_gate.approved &&\n",
    )
    load = _load(flow_folder)
    expressions = [issue.pointer for issue in load.issues if issue.code == loader.EXPRESSION]
    assert expressions == ["/gates/3/requires/human/0"]
    assert loader.CONTRACT in _codes(load)


def test_a_file_that_isnt_yaml_gives_one_structural_finding_with_its_line(flow_folder: Path) -> None:
    text = _seed(
        flow_folder,
        "flow.yaml",
        "  dispatch: {file: dispatch.celpolicy, rules_version: 1}",
        "  dispatch: {file: [",
    )
    issue = _only(_load(flow_folder), UNREADABLE)
    line, _ = _where(text, "  rigor: {file")
    assert issue.line == line
    assert issue.excerpt is None and "dispatch" not in issue.message


def test_yaml_error_uses_read_error_finding(flow_folder: Path) -> None:
    """FR-042: the loader's YAML error is spec 008's read-error finding (bead bhn-hzwe), the one the record reader
    gives, with the file, the line and the column and nothing quoted from the file."""
    text = _seed(
        flow_folder,
        "flow.yaml",
        "dispatch: {file: dispatch.celpolicy, rules_version: 1}",
        "dispatch: {file: [",
    )
    broken = text.encode()
    [finding] = _load_with(flow_folder, broken).findings()
    with pytest.raises(FormatError) as raised:
        parse_yaml(text)
    [read_error] = RecordReadError.from_format("flow.yaml", raised.value).findings()
    assert (finding.code, finding.path, finding.line, finding.column) == (
        "record.unreadable",
        "flow.yaml",
        225,
        3,
    )
    assert read_error.message == "line 225: is not valid YAML, at column 3"
    assert finding.message == "this file can't be read as YAML, so nothing else in it is checked"
    assert (finding.line, finding.column) == (read_error.line, read_error.column)
    assert "dispatch" not in finding.message and "rules_version" not in finding.message


def test_a_flow_file_that_isnt_utf8_is_a_read_error_at_its_line(flow_folder: Path) -> None:
    raw = (flow_folder / "flow.yaml").read_bytes().replace(b"flow_version: 1\n", b"flow_version: 1\n# \xff\n")
    [finding] = _load_with(flow_folder, raw).findings()
    assert (finding.code, finding.path, finding.line, finding.column) == (
        "record.unreadable",
        "flow.yaml",
        14,
        3,
    )


def test_a_flow_file_with_cr_only_line_ends_reports_the_bad_byte_at_its_own_line_and_column(
    flow_folder: Path,
) -> None:
    load = _load_with(flow_folder, b"a: 1\rb: 2\r# \xff\r")
    assert load.flow is None
    [finding] = load.findings()
    assert (finding.code, finding.path, finding.line, finding.column) == (
        "record.unreadable",
        "flow.yaml",
        3,
        3,
    )


def test_a_nul_byte_in_a_flow_file_is_reported_at_its_line_and_column(flow_folder: Path) -> None:
    load = _load_with(flow_folder, b"a: 1\nb:\x00\n")
    assert load.flow is None
    [finding] = load.findings()
    assert (finding.code, finding.path, finding.line, finding.column) == (
        "record.unreadable",
        "flow.yaml",
        2,
        3,
    )


def test_ir085_flow_file(flow_folder: Path) -> None:
    """IR-085 on a flow file: a malformed one gives status `error` with a finding that names the file and line in
    its guidance, and nothing raises (008 FR-035; RULE-08)."""
    _seed(
        flow_folder,
        "flow.yaml",
        "dispatch: {file: dispatch.celpolicy, rules_version: 1}",
        "dispatch: {file: [",
    )
    load = _load(flow_folder)
    envelope = build(ResultParts(status=EnvelopeStatus.error, findings=load.findings()))
    assert envelope.status is EnvelopeStatus.error
    assert [finding.code for finding in envelope.findings] == ["record.unreadable"]
    assert envelope.guidance is not None
    assert 'at "flow.yaml:225:3"' in envelope.guidance


def test_without_a_cel_host_the_load_is_refused(flow_folder: Path) -> None:
    load = load_flow(flow_source(flow_folder), rule_lists=verified_bundles(flow_folder))
    assert _codes(load) == [loader.CEL_UNAVAILABLE]
    with pytest.raises(CelUnavailableError):
        CelHostUnavailable().eval(object(), {})


def test_a_rule_list_without_a_verified_bundle_is_refused(flow_folder: Path) -> None:
    rule_lists = verified_bundles(flow_folder)
    del rule_lists[RuleListKind.dispatch]
    rule_lists[RuleListKind.rigor] = rule_lists[RuleListKind.fidelity]  # bound to another list
    load = _load(flow_folder, rule_lists)
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (loader.BUNDLE_UNVERIFIED, "/rules/dispatch"),
        (loader.BUNDLE_UNVERIFIED, "/rules/rigor"),
    ]


def test_a_verified_bundle_counts_only_for_its_own_file_and_bytes(flow_folder: Path) -> None:
    rule_lists = verified_bundles(flow_folder)
    # flow.yaml names another, well-formed file for dispatch: the dispatch bundle is of another source.
    _seed(flow_folder, "flow.yaml", "{file: dispatch.celpolicy,", "{file: other/dispatch.celpolicy,")
    # The bytes handed over for rigor aren't the bytes its bundle verified.
    rigor = rule_lists[RuleListKind.rigor]
    rule_lists[RuleListKind.rigor] = VerifiedRuleList(rigor.kind, rigor.source + b"\n", rigor.bundle)
    assert hashlib.sha256(rigor.source + b"\n").hexdigest() != rigor.bundle.rule_list.source_sha256
    load = _load(flow_folder, rule_lists)
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (loader.BUNDLE_UNVERIFIED, "/rules/dispatch"),
        (loader.BUNDLE_UNVERIFIED, "/rules/rigor"),
    ]


def test_a_flow_rule_list_in_a_top_level_provider_folder_is_refused(flow_folder: Path) -> None:
    # A finding about provider/acme/dispatch.celpolicy would read as provider acme's dispatch.celpolicy.
    _seed(flow_folder, "flow.yaml", "{file: dispatch.celpolicy,", "{file: provider/acme/dispatch.celpolicy,")
    load = _load(flow_folder)
    assert load.flow is None
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (loader.RESERVED_ROOT, "/rules/dispatch/file")
    ]
    assert "provider/acme" not in load.issues[0].message
    # A provider folder further down is a project folder like any other.
    _seed(flow_folder, "flow.yaml", "provider/acme/dispatch", "design/provider/dispatch")
    load = _load(flow_folder)
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (loader.BUNDLE_UNVERIFIED, "/rules/dispatch")
    ]


def test_a_malformed_rule_list_file_name_is_refused_without_its_value(flow_folder: Path) -> None:
    host = "/home/someone/private.celpolicy"
    _seed(flow_folder, "flow.yaml", "fidelity: {file: fidelity.celpolicy,", f"fidelity: {{file: {host},")
    load = _load(flow_folder)
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (loader.CONTRACT, "/rules/fidelity/file")
    ]
    finding = load.issues[0].finding()
    assert finding.path == "flow.yaml" and "private" not in finding.message


def test_a_flow_that_sets_the_reapproval_scope_loads_with_its_checked_program(flow_folder: Path) -> None:
    _seed(flow_folder, "flow.yaml", "\nrules:\n", '\nreapproval_scope: "true"\n\nrules:\n')
    cel = SyntaxOnlyCel()
    load = _load(flow_folder, cel=cel)
    assert load.issues == ()
    assert load.flow is not None
    assert (ScopeSlot.approval_scope_selector, "true") in cel.checked
    assert load.flow.program("/reapproval_scope") is not None


def test_a_checked_reapproval_scope_with_no_program_is_refused_at_load(flow_folder: Path) -> None:
    _seed(flow_folder, "flow.yaml", "\nrules:\n", '\nreapproval_scope: "true"\n\nrules:\n')
    load = _load(flow_folder, cel=TypedCel({"true": CelCheck((), "bool", None)}))
    assert load.flow is None
    issue = _only(load, loader.EXPRESSION)
    assert issue.pointer == "/reapproval_scope"
    assert issue.message == "the checker gave no checked program for this approval_scope_selector expression"


def test_a_reapproval_scope_that_doesnt_check_is_refused_at_its_pointer(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "\nrules:\n", '\nreapproval_scope: "true &&"\n\nrules:\n')
    issue = _only(_load(flow_folder), loader.EXPRESSION)
    assert issue.pointer == "/reapproval_scope"
    assert issue.line == _where(text, '"true &&"')[0]


def test_a_value_that_breaks_the_flow_contract_is_located_without_its_text(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "{from: ground, to: intent,", "{from: ground, to: nowhere,")
    issue = _only(_load(flow_folder), loader.CONTRACT)
    _located(issue, "flow.yaml", "/edges/0/to", _where(text, "nowhere"))
    assert "nowhere" not in issue.message


_LAYOUT = "  layout:\n    guides: {lead: guides/layout.md}\n"


def test_a_stages_recheck_domains_load_as_listed(flow_folder: Path) -> None:
    _seed(flow_folder, "flow.yaml", _LAYOUT, _LAYOUT + "    recheck_domains: [geometry, interface]\n")
    load = _load(flow_folder)
    assert load.issues == ()
    assert load.flow is not None
    stages = load.flow.flow.stages
    assert [domain.value for domain in stages.layout.recheck_domains or ()] == ["geometry", "interface"]
    assert stages.parts.recheck_domains is None


@pytest.mark.parametrize(
    ("domains", "pointer"),
    [
        ("[geometry, colour]", "/stages/layout/recheck_domains/1"),
        ("[geometry, geometry]", "/stages/layout/recheck_domains"),
        ("[]", "/stages/layout/recheck_domains"),
    ],
    ids=["unknown-domain", "repeated-domain", "empty-list"],
)
def test_a_recheck_domains_list_the_contract_refuses_is_located(
    flow_folder: Path, domains: str, pointer: str
) -> None:
    _seed(flow_folder, "flow.yaml", _LAYOUT, _LAYOUT + f"    recheck_domains: {domains}\n")
    issue = _only(_load(flow_folder), loader.CONTRACT)
    assert (issue.file, issue.pointer) == ("flow.yaml", pointer)


# When spec 002's host adapter lands (bhn-fl87), this case drops its skip and swaps the syntax-only stand-in that
# `_load` passes for the adapter: the skip alone isn't the whole change.
@pytest.mark.skip(
    reason="type checks need spec 002's host adapter, which the stand-in can't replace (bead bhn-fl87)"
)
def test_a_requirement_that_gives_a_number_is_refused(flow_folder: Path) -> None:
    text = _seed(flow_folder, "flow.yaml", "- record.frozen.present\n", "- record.made_parts.size()\n")
    issue = _only(_load(flow_folder), loader.NOT_BOOLEAN)
    _located(issue, "flow.yaml", "/gates/3/requires/human/1", _where(text, "record.made_parts.size()"))


def test_a_malformed_record_gives_findings_before_any_evaluation(lamp_arm: Path) -> None:
    assert read_evaluation_record(lamp_arm).record is not None
    product = lamp_arm / "design" / "product.yaml"
    product.write_text(product.read_text(encoding="utf-8").replace("record_version: 3", "record_version: [3"))
    read = read_evaluation_record(lamp_arm)
    assert read.record is None
    assert [(finding.code, finding.path) for finding in read.findings] == [
        ("record.unreadable", "design/product.yaml")
    ]
    assert "[" not in read.findings[0].message and "line" not in read.findings[0].message


def test_a_record_version_that_cant_be_formatted_is_a_finding(lamp_arm: Path) -> None:
    product = lamp_arm / "design" / "product.yaml"
    huge = "0x" + "f" * 5000
    product.write_text(
        product.read_text(encoding="utf-8").replace("record_version: 3", f"record_version: {huge}")
    )
    read = read_evaluation_record(lamp_arm)
    assert read.record is None
    assert [(finding.code, finding.path, finding.pointer) for finding in read.findings] == [
        ("record.version_unsupported", "design/product.yaml", "/record_version")
    ]


def test_a_record_finding_never_quotes_the_files_values(lamp_arm: Path) -> None:
    requirements = lamp_arm / "design" / "requirements.yaml"
    text = requirements.read_text(encoding="utf-8")
    requirements.write_text(text.replace("requirements:", f"secret_field: {SECRET}\nrequirements:", 1))
    read = read_evaluation_record(lamp_arm)
    assert read.record is None and read.findings
    assert all(SECRET not in finding.message for finding in read.findings)
    assert {finding.path for finding in read.findings} == {"design/requirements.yaml"}


def test_an_unsupported_record_version_leaves_the_other_files_checked(lamp_arm: Path) -> None:
    product = lamp_arm / "design" / "product.yaml"
    product.write_text(product.read_text(encoding="utf-8").replace("record_version: 3", "record_version: 99"))
    requirements = lamp_arm / "design" / "requirements.yaml"
    text = requirements.read_text(encoding="utf-8")
    requirements.write_text(text.replace("requirements:", "stray_field: 1\nrequirements:", 1))
    read = read_evaluation_record(lamp_arm)
    assert {(finding.code, finding.path) for finding in read.findings} >= {
        ("record.version_unsupported", "design/product.yaml"),
        ("record.schema", "design/requirements.yaml"),
    }
    assert all("99" not in finding.message for finding in read.findings)


def test_a_decision_file_name_with_a_backslash_is_named_by_its_folder(lamp_arm: Path) -> None:
    decisions = lamp_arm / "design" / "decisions"
    decisions.mkdir(exist_ok=True)
    (decisions / f"DR-999-{SECRET}\\x.md").write_text("---\nid: DR-999\n---\n", encoding="utf-8")
    read = read_evaluation_record(lamp_arm)
    assert read.record is None
    assert [(finding.code, finding.path) for finding in read.findings] == [
        ("decision.file_name", "design/decisions")
    ]
    assert SECRET not in read.findings[0].message


# FR-063: the bounds, each on a fixture just over it. The file-size and depth bounds are the record store's fixed
# constants, and the finding names each by these words.
_TEXT_CAP = "fixed text-read cap"
_YAML_DEPTH = "fixed YAML depth"


def _padded(text: str, size: int) -> bytes:
    """`text` with a trailing YAML comment that brings it to `size` bytes. The comment holds the sensitive
    literal, so a finding that quoted the file would show it."""
    raw = (text if text.endswith("\n") else text + "\n").encode() + f"# {SECRET} ".encode()
    assert len(raw) < size
    return raw + b"x" * (size - len(raw))


def _nested(levels: int) -> str:
    """A top-level key whose value nests so that, with the file's top-level mapping, there are `levels` levels."""
    return f"{SECRET}: " + "[" * (levels - 1) + "]" * (levels - 1) + "\n"


def _bound(issue: LoadIssue, file: str, limit: str) -> None:
    assert (issue.code, issue.file, issue.pointer, issue.line, issue.excerpt) == (
        limits.LIMIT_EXCEEDED,
        file,
        "",
        None,
        None,
    )
    assert limit in issue.message
    assert SECRET not in issue.finding().message


def _load_with(
    folder: Path, source: bytes, bounds: FlowLimits = DEFAULT_LIMITS, cel: SyntaxOnlyCel | None = None
) -> FlowLoad:
    return _bounded(
        load_flow(
            source,
            cel=SyntaxOnlyCel() if cel is None else cel,
            rule_lists=verified_bundles(folder),
            limits=bounds,
        ),
        bounds,
    )


def test_a_flow_file_over_the_fixed_text_read_cap_is_refused_before_a_parse(flow_folder: Path) -> None:
    text = flow_source(flow_folder).decode()
    cel = SyntaxOnlyCel()
    over = _load_with(flow_folder, _padded(text, MAX_TEXT_BYTES + 1), cel=cel)
    _bound(_only(over, limits.LIMIT_EXCEEDED), "flow.yaml", f"{_TEXT_CAP}, {MAX_TEXT_BYTES} bytes")
    assert cel.checked == []  # refused before any parse, so no expression was reached
    at = _load_with(flow_folder, _padded(text, MAX_TEXT_BYTES))
    assert at.flow is not None, at.issues


def test_flow_file_over_depth_bound(flow_folder: Path) -> None:
    text = flow_source(flow_folder).decode()
    cel = SyntaxOnlyCel()
    over = _load_with(flow_folder, (text + _nested(MAX_YAML_DEPTH + 1)).encode(), cel=cel)
    _bound(_only(over, limits.LIMIT_EXCEEDED), "flow.yaml", f"{_YAML_DEPTH}, {MAX_YAML_DEPTH} levels")
    assert cel.checked == []
    # At the bound the file is parsed, and the contract refuses the key it doesn't declare.
    at = _codes(_load_with(flow_folder, (text + _nested(MAX_YAML_DEPTH)).encode()))
    assert limits.LIMIT_EXCEEDED not in at and loader.CONTRACT in at


def _with_flow_tail(folder: Path, tail: str) -> FlowLoad:
    return _load_with(folder, (flow_source(folder).decode() + tail).encode())


def _alias_refused(load: FlowLoad, tail_line: int) -> None:
    issue = _only(load, limits.ALIAS_NOT_ALLOWED)
    assert (issue.file, issue.pointer, issue.excerpt) == ("flow.yaml", "", None)
    assert issue.line == tail_line and issue.column is not None
    assert issue.caret == ""
    assert SECRET not in issue.finding().message


def test_an_alias_to_a_collection_is_refused_before_it_is_built(flow_folder: Path) -> None:
    # Billion laughs: nine levels of nine aliases each would build 9**9 strings.
    laughs = [f"{SECRET}0: &l0 [lol, lol, lol, lol, lol, lol, lol, lol, lol]\n"]
    laughs += [f"l{level}: &l{level} [{', '.join([f'*l{level - 1}'] * 9)}]\n" for level in range(1, 10)]
    first_alias_line = flow_source(flow_folder).decode().count("\n") + 2
    _alias_refused(_with_flow_tail(flow_folder, "".join(laughs)), first_alias_line)


def test_an_alias_to_a_sequence_still_open_is_refused(flow_folder: Path) -> None:
    # The alias names the sequence it is inside, so building it would never end.
    line = flow_source(flow_folder).decode().count("\n") + 1
    _alias_refused(_with_flow_tail(flow_folder, f"{SECRET}: &loop [a, *loop]\n"), line)


def test_an_alias_to_a_scalar_still_loads(flow_folder: Path) -> None:
    _seed(
        flow_folder,
        "flow.yaml",
        "guard: record.use_case.present}",
        "guard: &present record.use_case.present}",
    )
    _seed(flow_folder, "flow.yaml", "guard: record.bom.reconciled}", "guard: *present}")
    load = _load(flow_folder)
    assert load.flow is not None, load.issues


def test_a_rule_list_over_its_bound_is_refused_without_a_parse(flow_folder: Path) -> None:
    path = flow_folder / "fidelity.celpolicy"
    path.write_text(path.read_text(encoding="utf-8") + _nested(MAX_YAML_DEPTH + 1), encoding="utf-8")
    _bound(_only(_load(flow_folder), limits.LIMIT_EXCEEDED), "fidelity.celpolicy", _YAML_DEPTH)


@pytest.mark.parametrize(
    "kind", [RuleListKind.checks_by_iteration, RuleListKind.dispatch, RuleListKind.rigor]
)
def test_every_verified_rule_list_meets_the_size_bound_before_it_is_admitted(
    flow_folder: Path, kind: RuleListKind
) -> None:
    path = flow_folder / f"{kind.value.replace('_', '-')}.celpolicy"
    text = path.read_text(encoding="utf-8")
    path.write_bytes(_padded(text, MAX_TEXT_BYTES))
    at = _load(flow_folder)
    assert at.flow is not None, at.issues
    path.write_bytes(_padded(text, MAX_TEXT_BYTES + 1))
    over = _load(flow_folder)
    _bound(_only(over, limits.LIMIT_EXCEEDED), path.name, _TEXT_CAP)


def test_policy_file_over_size_bound() -> None:
    example = schema_at("https://benchhand.github.io/benchhand/contracts/record/policy.schema.json")[
        "examples"
    ][1]
    text = yaml.safe_dump(example, sort_keys=False)
    over = file_bound(documents.POLICY.path, _padded(text, MAX_TEXT_BYTES + 1))
    assert over is not None
    _bound(over, "design/policy.yaml", _TEXT_CAP)
    assert file_bound(documents.POLICY.path, _padded(text, MAX_TEXT_BYTES)) is None


def test_file_bound_leaves_an_oversized_version_directive_to_the_parse_after() -> None:
    raw = ("%YAML 1." + "9" * 5000 + "\n---\na: 1\n").encode()
    assert len(raw) < MAX_TEXT_BYTES
    assert file_bound("flow.yaml", raw) is None


def _undeclared_edges(folder: Path, count: int) -> None:
    edges = "".join("  - {from: ground, to: intent, gate: no_such_gate}\n" for _ in range(count))
    _seed(folder, "flow.yaml", "edges:\n", "edges:\n" + edges)


def test_diagnostics_cap(flow_folder: Path) -> None:
    _undeclared_edges(flow_folder, 101)
    issues = _load(flow_folder).issues
    assert [issue.code for issue in issues] == [loader.UNDECLARED_GATE] * 100 + [limits.TOO_MANY_ISSUES]
    assert [issue.pointer for issue in issues[:100]] == [f"/edges/{index}/gate" for index in range(100)]
    cap = issues[-1]
    assert (cap.file, cap.line) == ("flow.yaml", None)
    assert cap.message.startswith("1 more issues") and "flow.max_issues, 100" in cap.message


def test_diagnostics_at_the_cap_are_all_reported(flow_folder: Path) -> None:
    _undeclared_edges(flow_folder, 100)
    assert _codes(_load(flow_folder)) == [loader.UNDECLARED_GATE] * 100


def test_a_limit_is_tuned_up_to_its_ceiling(flow_folder: Path) -> None:
    raised = FlowLimits(max_issues=FlowLimits.ceiling("max_issues"))
    _undeclared_edges(flow_folder, 101)
    assert _codes(_load_with(flow_folder, flow_source(flow_folder), raised)) == [loader.UNDECLARED_GATE] * 101
    assert FlowLimits.ceiling("max_issues") == 1600
    with pytest.raises(ValueError, match="flow.max_issues must be from 1 to 1600"):
        FlowLimits(max_issues=1601)
    for not_an_int in (True, 2.0):
        with pytest.raises(ValueError, match="flow.max_issues must be from 1 to 1600"):
            FlowLimits(max_issues=not_an_int)  # type: ignore[arg-type]


def test_shipped_flow_within_bounds() -> None:
    for name in ("flow.yaml", "hybrid.yaml", "hybrid-2.yaml"):
        source = (SHIPPED_FLOW / name).read_bytes()
        assert file_bound(name, source) is None, name
        load = _bounded(load_flow(source, cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists()))
        assert load.flow is not None, load.issues
    for path in sorted(SHIPPED_FLOW.iterdir(), key=lambda entry: entry.name):
        if path.name.endswith(".celpolicy"):
            assert file_bound(path.name, path.read_bytes()) is None, path.name


# The hybrid profile (spec 001, FR-066 to FR-074): the loadable hybrid fixture, seeded with one refusal each.


def test_the_hybrid_profile_loads_clean_on_the_stand_in(hybrid_folder: Path) -> None:
    load = _load(hybrid_folder)
    assert load.issues == ()
    assert load.flow is not None
    flow = load.flow.flow
    assert flow.phases is not None and [phase.id for phase in flow.phases][-1] == "make_and_test"
    assert flow.commitments is not None and flow.commitments.approach.gate == "layout_freeze"


def test_the_commitment_kinds_are_the_contracts() -> None:
    assert set(loader.COMMITMENT_GATES) == set(FlowCommitments.model_fields)


def test_a_stage_in_no_phase_is_refused_at_the_stage(hybrid_folder: Path) -> None:
    text = _seed(
        hybrid_folder, "flow.yaml", "critique, reconcile, design_freeze]", "critique, design_freeze]"
    )
    issue = _only(_load(hybrid_folder), loader.PHASE_MISSING_STAGE)
    line, _ = _where(text, "  reconcile:\n")
    _located(issue, "flow.yaml", "/stages/reconcile", (line + 1, 5))


def test_a_stage_in_two_phases_is_refused_at_its_second_listing(hybrid_folder: Path) -> None:
    text = _seed(hybrid_folder, "flow.yaml", "reconcile, design_freeze]", "reconcile, design_freeze, layout]")
    issue = _only(_load(hybrid_folder), loader.PHASE_REPEATED_STAGE)
    line, column = _where(text, "design_freeze, layout]")
    _located(issue, "flow.yaml", "/phases/2/stages/7", (line, column + len("design_freeze, ")))
    assert str(_where(text, "  - id: choose")[0]) in issue.message


def test_a_stage_in_the_optional_phase_is_refused_at_its_listing(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", "stages: [ground, intent, specify]", "stages: [intent, specify]")
    text = _seed(
        hybrid_folder, "flow.yaml", "stages: []\n    optional: true", "stages: [ground]\n    optional: true"
    )
    issue = _only(_load(hybrid_folder), loader.OPTIONAL_PHASE_STAGES)
    line, column = _where(text, "ground]\n    optional: true")
    _located(issue, "flow.yaml", "/phases/4/stages/0", (line, column))


def test_a_flow_with_phases_and_no_commitments_is_refused(hybrid_folder: Path) -> None:
    text = _seed(
        hybrid_folder,
        "flow.yaml",
        "commitments:\n  brief: {gate: brief, items: [requirement, verification]}\n"
        "  approach: {gate: layout_freeze, items: [variant, scores, interface]}\n"
        "  freeze: {gate: design_freeze}\n  issue: {gate: release}\n",
        "",
    )
    issue = _only(_load(hybrid_folder), loader.COMMITMENTS_MISSING)
    line, _ = _where(text, "  - id: brief\n    label: Brief")
    _located(issue, "flow.yaml", "/phases", (line, 3))


def test_a_commitment_moved_to_an_agent_owned_gate_is_refused(hybrid_folder: Path) -> None:
    text = _seed(hybrid_folder, "flow.yaml", "approach: {gate: layout_freeze,", "approach: {gate: parts , ")
    load = _load(hybrid_folder)
    # The parts gate doesn't ask, closes parts rather than layout, and the layout edge doesn't pass through it.
    assert [(issue.code, issue.pointer) for issue in load.issues] == [
        (loader.COMMITMENT_UNBOUND, "/gates/6/stage"),
        (loader.COMMITMENT_NOT_ASKING, "/gates/6/asks_user"),
        (loader.COMMITMENT_UNBOUND, "/edges/4/gate"),
        (loader.COMMITMENT_MOVED, "/commitments/approach/gate"),
    ]
    moved = load.issues[3]
    _located(moved, "flow.yaml", "/commitments/approach/gate", _where(text, "parts , "))
    assert "parts" not in moved.message


def test_a_commitment_on_an_undeclared_gate_is_refused(hybrid_folder: Path) -> None:
    text = _seed(hybrid_folder, "flow.yaml", "freeze: {gate: design_freeze}", "freeze: {gate: final_freeze}")
    load = _load(hybrid_folder)
    assert _codes(load) == [loader.COMMITMENT_MOVED, loader.COMMITMENT_UNDECLARED_GATE]
    for issue in load.issues:
        _located(issue, "flow.yaml", "/commitments/freeze/gate", _where(text, "final_freeze"))
        assert "final_freeze" not in issue.message


def test_a_commitment_gate_that_doesnt_ask_the_user_is_refused(hybrid_folder: Path) -> None:
    old = "  - id: brief\n    stage: specify\n    kind: single-human\n    asks_user: true\n"
    text = _seed(hybrid_folder, "flow.yaml", old, old.replace("asks_user: true", "asks_user: false"))
    issue = _only(_load(hybrid_folder), loader.COMMITMENT_NOT_ASKING)
    line, _ = _where(text, old.replace("true", "false"))
    _located(issue, "flow.yaml", "/gates/0/asks_user", (line + 3, 16))


def test_a_legacy_commitment_gate_that_doesnt_ask_the_user_is_refused(flow_folder: Path) -> None:
    old = "  - id: design_freeze\n    stage: design_freeze\n    kind: single-human\n"
    _seed(flow_folder, "flow.yaml", old, old + "    asks_user: false\n")
    issue = _only(_load(flow_folder), loader.COMMITMENT_NOT_ASKING)
    assert issue.pointer == "/gates/2/asks_user"


def test_a_flow_with_phases_refuses_a_human_step_without_asks_user(hybrid_folder: Path) -> None:
    old = "  - id: intent\n    stage: intent\n    kind: single-human\n    asks_user: false\n"
    text = _seed(hybrid_folder, "flow.yaml", old, old.replace("    asks_user: false\n", ""))
    issue = _only(_load(hybrid_folder), loader.ASKS_USER_MISSING)
    _located(issue, "flow.yaml", "/gates/1", (_where(text, "  - id: intent\n")[0], 5))


def test_a_repeated_asks_user_key_is_not_read_as_a_missing_one(hybrid_folder: Path) -> None:
    old = "  - id: intent\n    stage: intent\n    kind: single-human\n    asks_user: false\n"
    _seed(hybrid_folder, "flow.yaml", old, old + "    asks_user: false\n")
    assert [(issue.code, issue.pointer) for issue in _load(hybrid_folder).issues] == [
        (loader.DUPLICATE_KEY, "/gates/1/asks_user")
    ]


def test_a_route_to_an_undeclared_stage_or_role_is_refused(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", "activity: analysis/cad-analyst}", "activity: analysis/cad-sculptor}")
    text = _seed(hybrid_folder, "flow.yaml", "activity: layout/lead}", "activity: sketch/lead}")
    load = _load(hybrid_folder)
    assert _codes(load) == [loader.ROUTE_ACTIVITY_UNDECLARED, loader.ROUTE_ACTIVITY_UNDECLARED]
    stage, role = load.issues
    _located(stage, "flow.yaml", "/finding_routes/6/activity", _where(text, "sketch/lead"))
    _located(role, "flow.yaml", "/finding_routes/7/activity", _where(text, "analysis/cad-sculptor"))
    assert "stage" in stage.message and "role" in role.message
    assert all("sketch" not in issue.message and "sculptor" not in issue.message for issue in load.issues)


_FULL_SWEEP = (
    "  sweep.full:\n    top: motion\n    operation: sweep\n"
    "    options: {smoke: false, changed_only: null}\n    case_excludes: smoke\n"
)


@pytest.mark.parametrize(
    "entry",
    [
        # The regression of spec 001, "Engine regressions": the full sweep matched as motion.default_render.
        "  sweep.full: {top: motion, operation: motion_render}\n",
        _FULL_SWEEP.replace("smoke: false", "smoke: 0"),
        _FULL_SWEEP.replace("changed_only: null", "changed_only: []"),
        _FULL_SWEEP.replace("changed_only: null}", "changed_only: null, samples: 8}"),
        _FULL_SWEEP.replace("    case_excludes: smoke\n", ""),
        _FULL_SWEEP.replace("case_excludes: smoke", "case_excludes: smoke_coarse"),
        # The bundle identity changes and every filter still holds.
        _FULL_SWEEP.replace("operation: sweep", "operation: motion_render"),
        _FULL_SWEEP.replace("top: motion", "top: checks"),
        _FULL_SWEEP.replace("    operation: sweep\n", "    operation: sweep\n    producer: cad-motion\n"),
    ],
    ids=[
        "remapped",
        "smoke-not-false",
        "changed-only-set",
        "extra-option",
        "no-exclusion",
        "other-exclusion",
        "other-operation",
        "other-top",
        "extra-key",
    ],
)
def test_a_full_sweep_off_its_pinned_bundle_identity_is_refused(hybrid_folder: Path, entry: str) -> None:
    text = _seed(hybrid_folder, "flow.yaml", _FULL_SWEEP, entry)
    issue = _only(_load(hybrid_folder), loader.FULL_SWEEP_REMAPPED)
    line, _ = _where(text, entry)
    assert (issue.pointer, issue.line) == ("/check_evidence/sweep.full", line + (0 if "{top" in entry else 1))


def test_a_full_sweep_without_an_entry_is_its_own_check_bundle(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", _FULL_SWEEP, "")
    assert _load(hybrid_folder).issues == ()


def test_every_hybrid_refusal_is_reported_in_one_pass(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", "critique, reconcile, design_freeze]", "critique, design_freeze]")
    _seed(hybrid_folder, "flow.yaml", "issue: {gate: release}", "issue: {gate: design_freeze}")
    for gate in ("intent", "variant"):
        old = f"  - id: {gate}\n    stage: {'intent' if gate == 'intent' else 'concept'}\n"
        old += "    kind: single-human\n    asks_user: false\n"
        _seed(hybrid_folder, "flow.yaml", old, old.replace("    asks_user: false\n", ""))
    _seed(hybrid_folder, "flow.yaml", "activity: layout/lead}", "activity: layout/cad-clerk}")
    _seed(hybrid_folder, "flow.yaml", _FULL_SWEEP, "  sweep.full: {top: motion, operation: motion_render}\n")
    assert sorted(_codes(_load(hybrid_folder))) == sorted(
        [
            loader.PHASE_MISSING_STAGE,
            loader.ASKS_USER_MISSING,
            loader.ASKS_USER_MISSING,
            loader.COMMITMENT_MOVED,
            loader.COMMITMENT_UNBOUND,
            loader.COMMITMENT_UNBOUND,  # the design_freeze edge goes through the gate issue now names
            loader.ROUTE_ACTIVITY_UNDECLARED,
            loader.FULL_SWEEP_REMAPPED,
        ]
    )


def test_the_pinned_check_ids_are_the_shipped_checks_by_iteration_list() -> None:
    # The expected set is read from the list literals of the shipped list's outputs, never retyped. A
    # list literal is a "[" at the start of an output or after +, (, ? or :, not a subscript or an "in" operand.
    source = yaml.safe_load((SHIPPED_FLOW / "checks-by-iteration.celpolicy").read_text(encoding="utf-8"))
    listed: set[str] = set()
    for choice in source["rule"]["match"]:
        output = choice["output"]
        for opening in re.finditer(r"\[", output):
            before = output[: opening.start()].rstrip()
            if not before or before[-1] in "+(?:":
                listed.update(
                    re.findall(r'"([^"]*)"', output[opening.end() : output.index("]", opening.end())])
                )
    assert expected.PINNED_CHECK_IDS == listed


@pytest.mark.parametrize(
    ("key", "old", "new"),
    [
        # The replay review's case, from the other side: the default render matched as the full sweep.
        (
            "motion.default_render",
            "{top: motion, operation: motion_render}",
            "{top: motion, operation: sweep}",
        ),
        ("form_check.due", "{top: checks, kind: process}", "{top: checks, kind: process, producer: cad}"),
        ("fea.all_cases", "{top: checks, producer: cad-analysis}", "{top: checks, producer: cad}"),
        ("fea.stale_cases", "{top: checks, producer: cad-analysis}", "{top: motion, producer: cad-analysis}"),
        ("drawings.all", "{top: drawings}", "{top: drawings, case_excludes: sheet}"),
        # A check that has no entry is the check bundle named by its id, and an entry can't move it either.
        ("validate", None, "{top: checks, kind: process}"),
    ],
    ids=["render-as-sweep", "extra-key", "wider-producer", "other-top", "narrower", "unpinned-check"],
)
def test_a_pinned_check_off_its_bundle_identity_is_refused(
    hybrid_folder: Path, key: str, old: str | None, new: str
) -> None:
    if old is None:
        text = _seed(
            hybrid_folder,
            "flow.yaml",
            "  drawings.all: {top: drawings}\n",
            f"  drawings.all: {{top: drawings}}\n  {key}: {new}\n",
        )
    else:
        text = _seed(hybrid_folder, "flow.yaml", f"  {key}: {old}\n", f"  {key}: {new}\n")
    issue = _only(_load(hybrid_folder), loader.CHECK_EVIDENCE_REMAPPED)
    line, column = _where(text, f"  {key}: {new}\n")
    _located(issue, "flow.yaml", f"/check_evidence/{key}", (line, column + len(f"  {key}: ")))
    assert "cad" not in issue.message and "sheet" not in issue.message


def test_a_pinned_check_spelled_out_as_its_default_bundle_is_accepted(hybrid_folder: Path) -> None:
    _seed(
        hybrid_folder,
        "flow.yaml",
        "  drawings.all: {top: drawings}\n",
        "  drawings.all: {top: drawings}\n  validate: {top: checks, kind: validate}\n",
    )
    assert _load(hybrid_folder).issues == ()


@pytest.mark.parametrize(
    ("key", "old", "new"),
    [
        ("drawings.all", "{top: drawings}", "{top: drawings, kind: []}"),
        ("sweep.full", _FULL_SWEEP, "  sweep.full: {top: motion, operation: 7}\n"),
    ],
    ids=["pinned-check", "full-sweep"],
)
def test_an_invalid_selector_is_only_the_contracts_issue(
    hybrid_folder: Path, key: str, old: str, new: str
) -> None:
    # A selector the contract refuses isn't compared to the pin, so one fault gives one finding.
    if key == "sweep.full":
        _seed(hybrid_folder, "flow.yaml", old, new)
    else:
        _seed(hybrid_folder, "flow.yaml", f"  {key}: {old}\n", f"  {key}: {new}\n")
    issue = _only(_load(hybrid_folder), loader.CONTRACT)
    assert issue.pointer.startswith(f"/check_evidence/{key}/")


def test_a_check_evidence_key_that_is_no_pinned_check_id_is_refused(hybrid_folder: Path) -> None:
    text = _seed(hybrid_folder, "flow.yaml", "  sweep.full:\n", "  sweep.ful:\n")
    issue = _only(_load(hybrid_folder), loader.CHECK_UNKNOWN)
    line, _ = _where(text, "  sweep.ful:\n")
    _located(issue, "flow.yaml", "/check_evidence/sweep.ful", (line + 1, 5))
    assert "sweep" not in issue.message


def test_a_commitments_edge_through_an_agent_owned_gate_is_refused(hybrid_folder: Path) -> None:
    # The reviewer's case: the freeze commitment still names design_freeze, and the edge it guards goes through
    # the agent-owned intent gate.
    old = "{from: design_freeze, to: release, gate: design_freeze}"
    text = _seed(hybrid_folder, "flow.yaml", old, "{from: design_freeze, to: release, gate: intent}")
    issue = _only(_load(hybrid_folder), loader.COMMITMENT_UNBOUND)
    line, column = _where(text, "release, gate: intent}")
    _located(issue, "flow.yaml", "/edges/11/gate", (line, column + len("release, gate: ")))
    assert "intent" not in issue.message


def test_a_skip_edge_past_a_commitment_without_its_gate_is_refused(hybrid_folder: Path) -> None:
    old = "  - {from: design_freeze, to: release, gate: design_freeze}\n"
    _seed(hybrid_folder, "flow.yaml", old, old + "  - {from: reconcile, to: release}\n")
    issue = _only(_load(hybrid_folder), loader.COMMITMENT_UNBOUND)
    assert issue.pointer == "/edges/12"


def test_a_commitment_whose_transition_has_no_edge_is_refused(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", "  - {from: layout, to: parts, gate: layout_freeze}\n", "")
    load = _load(hybrid_folder)
    assert (loader.COMMITMENT_UNBOUND, "/commitments/approach/gate") in [
        (issue.code, issue.pointer) for issue in load.issues
    ]


def test_a_commitment_gate_on_another_stage_is_refused(hybrid_folder: Path) -> None:
    old = "  - id: release\n    stage: release\n"
    text = _seed(hybrid_folder, "flow.yaml", old, "  - id: release\n    stage: design_freeze\n")
    issue = _only(_load(hybrid_folder), loader.COMMITMENT_UNBOUND)
    line, _ = _where(text, "  - id: release\n")
    _located(issue, "flow.yaml", "/gates/4/stage", (line + 1, 12))


def test_a_repeated_phase_label_leaves_stage_coverage_checked(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", "    label: Brief\n", "    label: Brief\n    label: Brief\n")
    _seed(hybrid_folder, "flow.yaml", "critique, reconcile, design_freeze]", "critique, design_freeze]")
    assert [(issue.code, issue.pointer) for issue in _load(hybrid_folder).issues] == [
        (loader.PHASE_MISSING_STAGE, "/stages/reconcile"),
        (loader.DUPLICATE_KEY, "/phases/0/label"),
    ]


def test_a_repeated_stage_list_stops_stage_coverage(hybrid_folder: Path) -> None:
    old = "    stages: [concept, layout]\n"
    _seed(hybrid_folder, "flow.yaml", old, old + old)
    assert _codes(_load(hybrid_folder)) == [loader.DUPLICATE_KEY]


_STAGED_REQUIRES = (
    "    requires:\n"
    "      provisional:\n"
    '        - version.fast_checks.all(c, c.status == "pass")\n'
    "      full:\n"
    '        - full_check.status == "pass"\n'
    "      human:\n"
    "        - full_check.sweep.unproved_intervals.size() == 0\n"
)


def test_the_commitment_gate_kinds_are_the_hybrid_examples() -> None:
    # The pinned kinds are read back from the prototype's hybrid example, never retyped.
    example = yaml.safe_load((PROTOTYPE_FLOW / "hybrid-flow.yaml").read_text(encoding="utf-8"))
    kinds = {gate["id"]: gate["kind"] for gate in example["gates"]}
    gates = {kind: commitment["gate"] for kind, commitment in example["commitments"].items()}
    assert {kind: binding.gate_kind for kind, binding in loader.COMMITMENT_BINDINGS.items()} == {
        kind: kinds[gate] for kind, gate in gates.items()
    }


@pytest.mark.parametrize(
    ("old", "index"),
    [
        (
            "  - id: brief\n    stage: specify\n    kind: single-human\n    asks_user: true\n"
            "    requires:\n      human:\n",
            0,
        ),
        (
            "  - id: design_freeze\n    stage: design_freeze\n    kind: single-human\n    asks_user: true\n"
            "    requires:\n      human:\n",
            3,
        ),
    ],
    ids=["brief", "freeze"],
)
def test_a_commitment_gate_of_another_kind_is_refused(hybrid_folder: Path, old: str, index: int) -> None:
    head = old.split("    kind:")[0]
    staged = head + "    kind: provisional+full+human\n    asks_user: true\n" + _STAGED_REQUIRES
    text = _seed(hybrid_folder, "flow.yaml", old, staged)
    issue = _only(_load(hybrid_folder), loader.COMMITMENT_KIND)
    line, _ = _where(text, staged)
    _located(issue, "flow.yaml", f"/gates/{index}/kind", (line + 2, 11))
    assert "provisional" not in issue.message.split("than")[0]


_LAYOUT_FREEZE_SWEEP = (
    "        - >-\n"
    "          full_check.sweep.unproved_intervals.size() == 0\n"
    "          || decisions.items.exists(d, d.id in answer.cites\n"
    "          && d.accepts_unproved_intervals && d.version == version.label)\n"
    "  - id: parts\n"
)


def test_a_staged_gate_whose_human_step_reads_no_sweep_is_refused(flow_folder: Path) -> None:
    _seed(flow_folder, "flow.yaml", _LAYOUT_FREEZE_SWEEP, "  - id: parts\n")

    issue = _only(_load(flow_folder), loader.SWEEP_RULE_MISSING)

    assert (issue.file, issue.pointer) == ("flow.yaml", "/gates/4/requires/human")
    assert issue.message == (
        "a staged gate's human step reads full_check.sweep.unproved_intervals, and this one doesn't"
    )


def test_a_staged_gate_on_the_design_freeze_edge_of_a_flow_without_commitments_is_refused(
    flow_folder: Path,
) -> None:
    single = "  - id: design_freeze\n    stage: design_freeze\n    kind: single-human\n    requires:\n      human:\n"
    staged = (
        "  - id: design_freeze\n    stage: design_freeze\n    kind: provisional+full+human\n    requires:\n"
        '      provisional:\n        - version.fast_checks.all(c, c.status == "pass")\n'
        '      full:\n        - full_check.status == "pass"\n'
        "      human:\n        - full_check.sweep.unproved_intervals.size() == 0\n"
    )
    _seed(flow_folder, "flow.yaml", single, staged)

    issue = _only(_load(flow_folder), loader.FREEZE_EDGE_STAGED)

    assert (issue.file, issue.pointer) == ("flow.yaml", "/edges/11/gate")
    assert issue.message == (
        "the design freeze edge goes through a staged gate, and only a single human gate may guard it"
    )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            "  - {from: design_freeze, to: release, gate: design_freeze}\n",
            "  - {from: design_freeze, to: release, gate: [design_freeze]}\n",
        ),
        ("  - id: layout_freeze\n", "  - id: [layout_freeze]\n"),
    ],
    ids=["list-valued freeze gate", "list-valued staged gate id"],
)
def test_a_list_where_the_freeze_edge_check_reads_a_gate_id_is_the_contracts_issue(
    flow_folder: Path, old: str, new: str
) -> None:
    _seed(flow_folder, "flow.yaml", old, new)

    codes = _codes(_load(flow_folder))

    assert loader.CONTRACT in codes
    assert loader.FREEZE_EDGE_STAGED not in codes


def test_an_edge_through_the_issue_gate_is_refused_in_either_direction(hybrid_folder: Path) -> None:
    old = "  - {from: design_freeze, to: release, gate: design_freeze}\n"
    text = _seed(
        hybrid_folder, "flow.yaml", old, old + "  - {from: release, to: design_freeze, gate: release}\n"
    )
    issue = _only(_load(hybrid_folder), loader.COMMITMENT_UNBOUND)
    line, column = _where(text, "design_freeze, gate: release}")
    _located(issue, "flow.yaml", "/edges/12/gate", (line, column + len("design_freeze, gate: ")))


def test_a_repeated_guard_doesnt_hide_an_edge_off_its_commitment_gate(hybrid_folder: Path) -> None:
    guard = "    guard: record.requirements.size() > 0 && record.interfaces.present\n"
    _seed(hybrid_folder, "flow.yaml", "    gate: brief\n" + guard, "    gate: intent\n" + guard + guard)
    assert [(issue.code, issue.pointer) for issue in _load(hybrid_folder).issues] == [
        (loader.COMMITMENT_UNBOUND, "/edges/2/gate"),
        (loader.DUPLICATE_KEY, "/edges/2/guard"),
    ]


def test_a_repeated_edges_key_reports_no_crossing_as_missing(hybrid_folder: Path) -> None:
    _seed(hybrid_folder, "flow.yaml", "\nedges:\n", "\nedges:\n  - {from: ground, to: intent}\nedges:\n")
    assert [(issue.code, issue.pointer) for issue in _load(hybrid_folder).issues] == [
        (loader.DUPLICATE_KEY, "/edges")
    ]


# FR-006: policy-provider contributions, synthetic ones, since no provider has a phase (spec 002, Assumptions).

_NO_MATCH_OUTPUTS = {
    RuleListKind.checks_by_iteration: "'[]'",
    RuleListKind.dispatch: "'\"unknown\"'",
    RuleListKind.fidelity: "'\"none\"'",
    RuleListKind.rigor: "'[]'",
}
_OTHER_OUTPUTS = {
    RuleListKind.checks_by_iteration: "'[\"form_check\"]'",
    RuleListKind.dispatch: "'\"route.consistency\"'",
    RuleListKind.fidelity: "'\"F0\"'",
    RuleListKind.rigor: "'[\"a requirement\"]'",
}
_CONTRIBUTION_FILE = "contribution.yaml"


class RuleCel(SyntaxOnlyCel):
    """The stand-in, taking the rule-list slots too: an output is compiled with `stage` declared dyn and no other
    name, and evaluated by cel-expr-python, so a constant gives its value and an output that reads `stage` fails
    to evaluate, as the host's checker does for a name with no activation."""

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        if scope.value not in {kind.value for kind in RuleListKind}:
            return super().check(scope, expression)
        env = cel.NewEnv(variables={"stage": cel.Type.DYN})
        try:
            return CelCheck((), None, env.compile(expression))
        except RuntimeError:
            return CelCheck((CelIssue(1, 1, "a syntax error"),), None, None)


def _contribution(
    provider: str,
    kind: RuleListKind | None = None,
    last_output: str | None = None,
    gates: dict[str, dict[str, list[str]]] | None = None,
    pad: tuple[int, int] = (0, 0),
) -> ContributionSource:
    """A synthetic contribution file as the host hands it over: its bytes, with one rule list of `kind` ending in
    `last_output` (default: its no-match value), and `gates` requirements. `pad` adds comment bytes."""
    model: dict[str, object] = {}
    lists: dict[RuleListKind, VerifiedRuleList] = {}
    if kind is not None:
        file = f"{kind.value.replace('_', '-')}.celpolicy"
        output = _NO_MATCH_OUTPUTS[kind] if last_output is None else last_output
        source = (
            f'name: synthetic.{kind.value}\nrule:\n  match:\n    - condition: stage == "parts"\n'
            f"      output: {_OTHER_OUTPUTS[kind]}\n    - output: {output}\n"
        ).encode() + b"#" * pad[1]
        bundle = copy.deepcopy(schema_at(_BUNDLE)["examples"][0])
        bundle["rule_list"] |= {
            "file": file,
            "source_sha256": hashlib.sha256(source).hexdigest(),
            "scope": f"rule_list.{kind.value}",
            "kind": kind.value,
            "output_type": "string"
            if kind in (RuleListKind.dispatch, RuleListKind.fidelity)
            else "list(string)",
        }
        lists[kind] = VerifiedRuleList(kind, source, RulesBundle.model_validate(bundle))
        model["rules"] = {kind.value: {"file": file, "rules_version": 1}}
    if gates is not None:
        model["gates"] = gates
    document = yaml.safe_dump(model).encode() + b"#" * pad[0]
    return ContributionSource(provider, "1.0.0", _CONTRIBUTION_FILE, document, lists)


def _load_contributions(
    folder: Path, *contributions: ContributionSource, bounds: FlowLimits = DEFAULT_LIMITS
) -> FlowLoad:
    return _bounded(
        load_flow(
            flow_source(folder),
            cel=RuleCel(),
            rule_lists=verified_bundles(folder),
            contributions=contributions,
            limits=bounds,
        ),
        bounds,
    )


def test_valid_contributions_load_and_are_kept_in_ascending_provider_name(flow_folder: Path) -> None:
    zeta = _contribution("zeta", RuleListKind.fidelity, gates={"intent": {"human": ["true"]}})
    alpha = _contribution("alpha", RuleListKind.dispatch, gates={"parts": {"provisional": ["true"]}})
    load = _load_contributions(flow_folder, zeta, alpha)
    assert load.flow is not None, load.issues
    assert [c.provider for c in load.flow.contributions] == ["alpha", "zeta"]
    assert load.flow.contributions[0].version == "1.0.0"
    assert load.flow.contributions[0].path == _CONTRIBUTION_FILE
    assert set(load.flow.contributions[1].rule_lists) == {RuleListKind.fidelity}
    assert load.flow.contributions[0].contribution.gates is not None


@pytest.mark.parametrize("kind", list(RuleListKind))
def test_a_contributed_list_ending_in_another_value_is_refused_with_its_location(
    flow_folder: Path, kind: RuleListKind
) -> None:
    load = _load_contributions(flow_folder, _contribution("acme", kind, last_output=_OTHER_OUTPUTS[kind]))
    issue = _only(load, loader.CONTRIBUTION_LAST_CHOICE)
    assert issue.file == f"provider/acme/{kind.value.replace('_', '-')}.celpolicy"
    assert (issue.pointer, issue.line, issue.column) == ("/rule/match/1/output", 6, 15)
    assert "F0" not in issue.message
    assert "route.consistency" not in issue.message


@pytest.mark.parametrize(
    ("kind", "spelling"),
    [
        (RuleListKind.checks_by_iteration, "'[ ]'"),
        (RuleListKind.checks_by_iteration, "'[\"a\"].filter(x, false)'"),
        (RuleListKind.rigor, "'[] + []'"),
        (RuleListKind.dispatch, "'\"\\x75nknown\"'"),
        (RuleListKind.dispatch, "\"'''unknown'''\""),
        (RuleListKind.fidelity, "'\"\\u006eone\"'"),
        (RuleListKind.fidelity, '\'"no" + "ne"\''),
    ],
)
def test_a_contributed_list_is_judged_by_the_cel_value_of_its_last_output(
    flow_folder: Path, kind: RuleListKind, spelling: str
) -> None:
    load = _load_contributions(flow_folder, _contribution("acme", kind, last_output=spelling))
    assert load.flow is not None, load.issues


@pytest.mark.parametrize(
    ("kind", "spelling"),
    [
        (RuleListKind.fidelity, "'stage'"),
        (RuleListKind.dispatch, '\'(stage == "x") ? "unknown" : "unknown"\''),
        (RuleListKind.checks_by_iteration, "'[] + [stage]'"),
        (RuleListKind.dispatch, "'\"unknown\" +'"),
    ],
)
def test_a_contributed_last_output_that_is_no_constant_is_refused(
    flow_folder: Path, kind: RuleListKind, spelling: str
) -> None:
    load = _load_contributions(flow_folder, _contribution("acme", kind, last_output=spelling))
    assert _codes(load) == [loader.CONTRIBUTION_LAST_CHOICE]


def test_an_unavailable_cel_host_refuses_a_contributed_list(flow_folder: Path) -> None:
    load = load_flow(
        flow_source(flow_folder),
        cel=CelHostUnavailable(),
        rule_lists=verified_bundles(flow_folder),
        contributions=[_contribution("acme", RuleListKind.fidelity)],
    )
    assert load.flow is None
    assert [i.code for i in load.issues].count(loader.CEL_UNAVAILABLE) == 1


def test_a_contribution_for_an_undeclared_gate_is_refused_at_the_gate_key(
    flow_folder: Path,
) -> None:
    source = _contribution("acme", gates={"zq_undeclared_gate": {"human": ["true"]}})
    issue = _only(_load_contributions(flow_folder, source), loader.CONTRIBUTION_UNDECLARED_GATE)
    assert (issue.file, issue.pointer) == (f"provider/acme/{_CONTRIBUTION_FILE}", "/gates/zq_undeclared_gate")
    assert (issue.line, issue.column) == (3, 5)
    assert str(flow_folder) not in issue.finding().model_dump_json()


def test_a_contribution_for_a_step_its_gate_lacks_is_refused(flow_folder: Path) -> None:
    gates = {"intent": {"provisional": ["true"], "human": ["true"]}, "parts": {"full": ["true"]}}
    issue = _only(
        _load_contributions(flow_folder, _contribution("acme", gates=gates)), loader.CONTRIBUTION_NO_STEP
    )
    assert (issue.file, issue.pointer) == (f"provider/acme/{_CONTRIBUTION_FILE}", "/gates/intent/provisional")
    assert issue.line is not None


@pytest.mark.parametrize(
    ("gate", "step", "accepted"),
    [
        ("intent", "provisional", False),
        ("intent", "full", False),
        ("intent", "human", True),
        ("parts", "provisional", True),
        ("parts", "full", True),
        ("parts", "human", True),
    ],
)
def test_each_gate_kind_accepts_exactly_its_own_steps(
    flow_folder: Path, gate: str, step: str, accepted: bool
) -> None:
    load = _load_contributions(flow_folder, _contribution("acme", gates={gate: {step: ["true"]}}))
    if accepted:
        assert load.flow is not None, load.issues
    else:
        issue = _only(load, loader.CONTRIBUTION_NO_STEP)
        assert issue.pointer == f"/gates/{gate}/{step}"


def test_an_unavailable_cel_host_keeps_the_providers_other_findings(flow_folder: Path) -> None:
    """The first list can't be checked (no CEL host); the later, oversized one still gets its bound check."""
    first = _contribution("acme", RuleListKind.checks_by_iteration)
    second = _contribution("acme", RuleListKind.dispatch, pad=(0, 0))
    both = ContributionSource(
        "acme",
        "1.0.0",
        _CONTRIBUTION_FILE,
        yaml.safe_dump(
            {
                "rules": {
                    "checks_by_iteration": {"file": "checks-by-iteration.celpolicy", "rules_version": 1},
                    "dispatch": {"file": "dispatch.celpolicy", "rules_version": 1},
                }
            }
        ).encode(),
        {**first.rule_lists, **second.rule_lists},
    )
    oversized = _contribution("acme", RuleListKind.dispatch, pad=(0, MAX_TEXT_BYTES))
    both = replace(both, rule_lists={**first.rule_lists, **oversized.rule_lists})
    load = load_flow(
        flow_source(flow_folder),
        cel=CelHostUnavailable(),
        rule_lists=verified_bundles(flow_folder),
        contributions=[both],
    )
    assert load.flow is None
    codes = sorted(i.code for i in load.issues)
    assert codes == sorted([loader.CEL_UNAVAILABLE, limits.LIMIT_EXCEEDED])
    over = next(i for i in load.issues if i.code == limits.LIMIT_EXCEEDED)
    assert over.file == "provider/acme/dispatch.celpolicy"


def test_every_contribution_refusal_is_reported_in_one_pass(flow_folder: Path) -> None:
    bad = _contribution(
        "acme",
        RuleListKind.fidelity,
        last_output="'\"F1\"'",
        gates={"nope": {"human": ["true"]}, "intent": {"full": ["true"]}},
    )
    assert sorted(_codes(_load_contributions(flow_folder, bad))) == sorted(
        [loader.CONTRIBUTION_LAST_CHOICE, loader.CONTRIBUTION_UNDECLARED_GATE, loader.CONTRIBUTION_NO_STEP]
    )


def test_a_contributed_list_over_its_bound_is_refused_not_treated_as_absent(flow_folder: Path) -> None:
    base = len(_contribution("acme", RuleListKind.fidelity).rule_lists[RuleListKind.fidelity].source)
    at = _load_contributions(
        flow_folder, _contribution("acme", RuleListKind.fidelity, pad=(0, MAX_TEXT_BYTES - base))
    )
    assert at.flow is not None, at.issues
    over = _load_contributions(
        flow_folder, _contribution("acme", RuleListKind.fidelity, pad=(0, MAX_TEXT_BYTES - base + 1))
    )
    issue = _only(over, limits.LIMIT_EXCEEDED)
    assert issue.file == "provider/acme/fidelity.celpolicy"
    assert _TEXT_CAP in issue.message


def test_a_gate_only_contribution_document_over_its_bound_is_refused_before_it_is_parsed(
    flow_folder: Path,
) -> None:
    gates = {"intent": {"human": ["true"]}}
    base = len(_contribution("acme", gates=gates).source)
    at = _load_contributions(flow_folder, _contribution("acme", gates=gates, pad=(MAX_TEXT_BYTES - base, 0)))
    assert at.flow is not None, at.issues
    over = _load_contributions(
        flow_folder, _contribution("acme", gates=gates, pad=(MAX_TEXT_BYTES - base + 1, 0))
    )
    issue = _only(over, limits.LIMIT_EXCEEDED)
    assert issue.file == f"provider/acme/{_CONTRIBUTION_FILE}"
    assert _TEXT_CAP in issue.message


def test_a_contribution_document_that_breaks_its_contract_is_located_in_its_file(flow_folder: Path) -> None:
    broken = ContributionSource("acme", "1.0.0", _CONTRIBUTION_FILE, b"gates: {}\nrules: {}\n", {})
    codes = _codes(_load_contributions(flow_folder, broken))
    assert set(codes) == {loader.CONTRACT}
    assert all(
        i.file == f"provider/acme/{_CONTRIBUTION_FILE}"
        for i in _load_contributions(flow_folder, broken).issues
    )


def test_a_contributed_list_without_its_verified_bundle_is_refused(flow_folder: Path) -> None:
    contribution = _contribution("acme", RuleListKind.fidelity)
    bare = replace(contribution, rule_lists={})
    _only(_load_contributions(flow_folder, bare), loader.BUNDLE_UNVERIFIED)


def test_a_contribution_is_copied_at_the_boundary(flow_folder: Path) -> None:
    contribution = _contribution("acme", RuleListKind.fidelity)
    load = _load_contributions(flow_folder, contribution)
    assert load.flow is not None
    kept = load.flow.contributions[0].rule_lists[RuleListKind.fidelity]
    assert kept is not contribution.rule_lists[RuleListKind.fidelity]
    assert kept.bundle is not contribution.rule_lists[RuleListKind.fidelity].bundle


# FR-004 and FR-064: each contributed gate requirement is checked into its checked program, and one that doesn't
# check refuses the load with a fixed finding.


def _requirements_only(provider: str, body: str) -> ContributionSource:
    """A gate-only contribution file whose bytes are `body`, so a test knows where each expression sits."""
    return ContributionSource(provider, "1.0.0", _CONTRIBUTION_FILE, body.encode(), {})


def test_each_contributed_requirement_is_checked_into_its_program(flow_folder: Path) -> None:
    checker = RuleCel()
    gates = {"parts": {"provisional": ["true", "1 == 2"]}, "intent": {"human": ["2 > 1"]}}
    load = load_flow(
        flow_source(flow_folder),
        cel=checker,
        rule_lists=verified_bundles(flow_folder),
        contributions=[_contribution("acme", gates=gates)],
    )
    assert load.flow is not None, load.issues
    (contribution,) = load.flow.contributions
    pointers = ["/gates/intent/human/0", "/gates/parts/provisional/0", "/gates/parts/provisional/1"]
    assert sorted(expression.pointer for expression in contribution.expressions) == pointers
    assert {expression.slot for expression in contribution.expressions} == {ScopeSlot.gate_requirement}
    for text in ("true", "1 == 2", "2 > 1"):
        assert (ScopeSlot.gate_requirement, text) in checker.checked
    values = [checker.eval(contribution.program(pointer), {}) for pointer in pointers]
    assert values == [True, True, False]
    with pytest.raises(KeyError):
        contribution.program("/gates/parts/provisional/2")


def test_a_contributed_requirement_that_doesnt_check_is_refused_without_its_literal(
    flow_folder: Path,
) -> None:
    line = f"      - 'record.x == \"{SECRET}\" &&'"
    body = f"gates:\n  parts:\n    provisional:\n{line}\n"
    load = _load_contributions(flow_folder, _requirements_only("acme", body))
    issue = _only(load, loader.EXPRESSION)
    assert (issue.file, issue.pointer) == (
        f"provider/acme/{_CONTRIBUTION_FILE}",
        "/gates/parts/provisional/0",
    )
    assert issue.line == 4 and issue.column is not None and issue.column > 9
    assert issue.message == "this contributed gate_requirement expression doesn't check"
    # The excerpt is the expression's line with the literal's content elided, and the caret marks the column.
    elided = '"' + "*" * len(SECRET) + '"'
    assert issue.excerpt is not None and elided in issue.excerpt
    assert issue.caret.index("^") == issue.column - 1
    shown = issue.finding().model_dump_json()
    assert SECRET not in shown
    assert issue.finding().message.endswith("\n" + issue.caret)


def test_a_contributed_requirement_whose_literal_bounds_are_unsure_shows_no_excerpt(
    flow_folder: Path,
) -> None:
    body = f"gates:\n  parts:\n    human:\n      - '\"{SECRET}\\q\"'\n"
    issue = _only(_load_contributions(flow_folder, _requirements_only("acme", body)), loader.EXPRESSION)
    assert issue.excerpt is None
    assert (issue.line, issue.column) != (None, None)
    assert SECRET not in issue.finding().model_dump_json()


def test_a_contributed_requirements_excerpt_is_cut_to_its_bound(flow_folder: Path) -> None:
    bounds = replace(DEFAULT_LIMITS, excerpt_max_chars=40)
    expression = " && ".join(["record.frozen.present"] * 10) + f' && "{SECRET}" &&'
    body = f"gates:\n  parts:\n    human:\n      - '{expression}'\n"
    load = _load_contributions(flow_folder, _requirements_only("acme", body), bounds=bounds)
    issue = _only(load, loader.EXPRESSION)
    assert issue.excerpt is not None and len(issue.excerpt) <= bounds.excerpt_max_chars
    assert "^" in issue.caret and SECRET not in issue.finding().model_dump_json()


def test_a_contributed_requirement_that_doesnt_give_bool_is_refused(flow_folder: Path) -> None:
    text = 'size(record.made_parts) + size("' + SECRET + '")'
    checker = TypedCel({text: CelCheck((), "int", object())})
    load = load_flow(
        flow_source(flow_folder),
        cel=checker,
        rule_lists=verified_bundles(flow_folder),
        contributions=[_contribution("acme", gates={"parts": {"full": [text]}})],
    )
    issue = _only(load, loader.NOT_BOOLEAN)
    assert (issue.file, issue.pointer) == (f"provider/acme/{_CONTRIBUTION_FILE}", "/gates/parts/full/0")
    assert issue.message == "this contributed gate_requirement expression doesn't give bool"
    assert SECRET not in issue.finding().model_dump_json()


def test_a_contributed_requirement_the_checker_gives_no_program_for_is_refused(flow_folder: Path) -> None:
    checker = TypedCel({"record.contributed.present": CelCheck((), "bool", None)})
    load = load_flow(
        flow_source(flow_folder),
        cel=checker,
        rule_lists=verified_bundles(flow_folder),
        contributions=[_contribution("acme", gates={"parts": {"human": ["record.contributed.present"]}})],
    )
    assert load.flow is None
    assert _only(load, loader.EXPRESSION).pointer == "/gates/parts/human/0"


class _ContributionsUnchecked(SyntaxOnlyCel):
    """The stand-in, with no checker for the one expression only a contribution gives."""

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        if expression == "record.contributed.present":
            raise CelUnavailableError(scope.value)
        return super().check(scope, expression)


def test_a_contributed_requirement_with_no_checker_refuses_the_load(flow_folder: Path) -> None:
    load = load_flow(
        flow_source(flow_folder),
        cel=_ContributionsUnchecked(),
        rule_lists=verified_bundles(flow_folder),
        contributions=[_contribution("acme", gates={"parts": {"human": ["record.contributed.present"]}})],
    )
    assert load.flow is None
    assert _codes(load) == [loader.CEL_UNAVAILABLE]


def test_every_contributed_requirement_issue_is_reported_in_one_pass(flow_folder: Path) -> None:
    acme = _contribution("acme", gates={"parts": {"provisional": ["true &&", "true"], "human": ["(("]}})
    beta = _contribution("beta", gates={"intent": {"human": ["|| false"]}})
    load = _load_contributions(flow_folder, acme, beta)
    assert {issue.code for issue in load.issues} == {loader.EXPRESSION}
    # One expression to a line: each broken one is reported, and the one that checks isn't.
    lines = {(issue.file, issue.line) for issue in load.issues}
    assert sorted(file for file, _ in lines) == [
        f"provider/acme/{_CONTRIBUTION_FILE}",
        f"provider/acme/{_CONTRIBUTION_FILE}",
        f"provider/beta/{_CONTRIBUTION_FILE}",
    ]
