# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""CelHost.check and CelHost.program (spec 002, FR-025, FR-026, FR-049; SC-001), and the string literal of a
rule-list output."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts import schema_at
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import (
    CelHost,
    CheckedProgram,
    CheckIssue,
    CheckResult,
    ProgramRefused,
    string_literal,
)
from benchhand_core.cel.findings import (
    CHECK_FAILED,
    CHECK_OUTPUT_TYPE,
    LATER_ISSUE_MESSAGE,
    LIMIT_EXCEEDED,
    NESTING_MESSAGE,
    located_finding,
)
from benchhand_core.cel.host import (
    PACKAGED_PROFILES,
    PROGRAM_ELSEWHERE,
    SLOT_OUTPUT_TYPES,
    ProgramRole,
    _verified_bundle_program,
    engine_issues,
)
from benchhand_core.cel.limits import MAX_EXPRESSION_DEPTH
from cel_expr_python import cel

from .conftest import GATE, TEST_PART, generated_host, rewrite_manifest

CHECKS = "rule_list.checks_by_iteration"
GATE_TYPE = "benchhand.contracts.flow.activation.GateFacts"
PART_TYPE = "benchhand.contracts.record.part.Part"
SELECTOR = "flow.reapproval_scope"
SCOPES = {
    ScopeSlot.gate_requirement: GATE,
    ScopeSlot.checks_by_iteration: CHECKS,
    ScopeSlot.approval_scope_selector: SELECTOR,
}


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost(SCOPES)


def _issue(host: CelHost, slot: ScopeSlot, expression: str) -> CheckIssue:
    result = host.check(slot, expression)
    assert result.program is None, "a refused expression has no program, so it is never evaluated"
    (issue,) = result.issues
    return issue


# --- SC-001: the four reject cases ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slot", "expression", "column", "message"),
    [
        (
            ScopeSlot.gate_requirement,
            'gate.nope == "G1"',
            5,
            f"{GATE_TYPE} has no field nope in this scope: the contract lacks it or the scope leaves it out",
        ),
        (ScopeSlot.gate_requirement, "gate.id == 1", 9, "no overload of _==_ takes (string, int)"),
        (ScopeSlot.gate_requirement, "approved", 1, "the scope declares no variable or function approved"),
    ],
    ids=["wrong-field", "wrong-operand-type", "undeclared-variable"],
)
def test_each_sc_001_reject_case_fails_the_check_at_its_line_and_column(
    host: CelHost, slot: ScopeSlot, expression: str, column: int, message: str
) -> None:
    assert _issue(host, slot, expression) == CheckIssue(CHECK_FAILED, 1, column, message)


def test_the_sc_001_omitted_field_case_fails_the_check_at_its_line_and_column(
    generated_profiles: Path,
) -> None:
    # On a generated test scope: no shipped scope omits a field.
    part = generated_host(generated_profiles, {ScopeSlot.checks_by_iteration: TEST_PART})
    message = (
        f"{PART_TYPE} has no field intent in this scope: the contract lacks it or the scope leaves it out"
    )
    assert _issue(part, ScopeSlot.checks_by_iteration, "part.intent") == CheckIssue(
        CHECK_FAILED, 1, 5, message
    )


def test_three_issues_are_returned_in_one_result(host: CelHost) -> None:
    expression = 'gate.nope == "x" &&\n  gate.id == 1 &&\n  approved'
    result = host.check(ScopeSlot.gate_requirement, expression)
    assert [(issue.code, issue.line, issue.column) for issue in result.issues] == [
        (CHECK_FAILED, 1, 5),
        (CHECK_FAILED, 2, 11),
        (CHECK_FAILED, 3, 3),
    ]
    assert [issue.message for issue in result.issues] == [
        f"{GATE_TYPE} has no field nope in this scope: the contract lacks it or the scope leaves it out",
        LATER_ISSUE_MESSAGE,
        LATER_ISSUE_MESSAGE,
    ]
    assert result.output_type is None
    assert result.program is None


def test_column_counts_code_points(host: CelHost) -> None:
    # `nope` starts at code point 19; counted in UTF-8 bytes it would be 20.
    assert _issue(host, ScopeSlot.gate_requirement, 'gate.id == "\u00e9" && nope').column == 19


# --- the output type ----------------------------------------------------------------------------------------


def test_a_well_typed_expression_gives_its_output_type_and_a_program(host: CelHost) -> None:
    result = host.check(ScopeSlot.gate_requirement, 'gate.id == "G1"')
    assert (result.issues, result.output_type) == ((), "bool")
    assert result.program is not None
    assert result.program.scope == GATE


def test_wrong_output_type_for_the_slot_is_refused(host: CelHost) -> None:
    result = host.check(ScopeSlot.gate_requirement, "gate.id")
    assert result.issues == (
        CheckIssue(CHECK_OUTPUT_TYPE, 1, 1, "this gate_requirement expression gives string, not bool"),
    )
    assert result.output_type == "string"
    assert result.program is None


def test_a_rule_list_slot_takes_its_kinds_output_type(host: CelHost) -> None:
    listed = host.check(ScopeSlot.checks_by_iteration, "stale.items.map(s, s.family)")
    assert listed.output_type == "list(string)"
    assert host.check(ScopeSlot.checks_by_iteration, "iteration").issues[0].code == CHECK_OUTPUT_TYPE


def test_a_selector_expression_over_the_declared_fields_checks_with_output_type_bool(host: CelHost) -> None:
    result = host.check(
        ScopeSlot.approval_scope_selector,
        "change.items.exists(c, c.kind == item.kind && c.id == item.id)",
    )
    assert (result.issues, result.output_type) == ((), "bool")
    assert result.program is not None
    assert result.program.scope == SELECTOR


def test_a_selector_expression_that_reads_an_undeclared_field_fails_the_check(host: CelHost) -> None:
    result = host.check(ScopeSlot.approval_scope_selector, 'item.nope == "x"')
    assert result.program is None
    (issue,) = result.issues
    assert (issue.code, issue.line, issue.column) == (CHECK_FAILED, 1, 5)
    assert issue.message.endswith(
        "has no field nope in this scope: the contract lacks it or the scope leaves it out"
    )


def test_slot_output_types_agree_with_the_bundle_contract() -> None:
    bundle = "https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json"
    rule_list = schema_at(bundle)["$defs"]["CompiledRuleList"]
    list_kinds = set(rule_list["if"]["properties"]["kind"]["enum"])
    kinds = rule_list["properties"]["kind"]
    kind_names = set(schema_at(bundle + kinds["$ref"])["enum"]) if "$ref" in kinds else set(kinds["enum"])
    for kind in kind_names:
        branch = "then" if kind in list_kinds else "else"
        assert SLOT_OUTPUT_TYPES[ScopeSlot(kind)] == rule_list[branch]["properties"]["output_type"]["const"]
    standalone = set(ScopeSlot) - {ScopeSlot(kind) for kind in kind_names}
    assert {SLOT_OUTPUT_TYPES[slot] for slot in standalone} == {"bool"}


def test_a_slot_without_a_scope_is_a_lookup_error(host: CelHost) -> None:
    with pytest.raises(LookupError):
        host.check(ScopeSlot.edge_guard, "true")


# --- the environment the manifest names ---------------------------------------------------------------------


def test_the_first_profiles_extensions_check_in_the_hosts_environment(host: CelHost) -> None:
    expression = (
        "math.greatest(1, 2) == 2 && [2, 1].sort() == [1, 2] && sets.contains([1, 2], [1]) "
        "&& optional.of(1).hasValue() && math.sqrt(4.0) == 2.0"
    )
    assert host.check(ScopeSlot.gate_requirement, expression).issues == ()


def test_both_options_hold_false(host: CelHost) -> None:
    cross_type = host.check(ScopeSlot.gate_requirement, "1 == 1.0")
    assert cross_type.issues[0].message == "no overload of _==_ takes (int, double)"
    assert host.check(ScopeSlot.gate_requirement, '[1, "a"].size() == 2').issues == ()


# --- FR-049: no source text beyond identifiers and types -----------------------------------------------------


def test_messages_hold_no_literal_of_the_expression(host: CelHost) -> None:
    expression = 'gate.id == "hunter2-literal" && gate.nope == "x" && "s3cret" + 1 == 2 && undeclared_v'
    result = host.check(ScopeSlot.gate_requirement, expression)
    assert len(result.issues) == 3
    for issue in result.issues:
        assert "hunter2" not in issue.message
        assert "s3cret" not in issue.message


def test_a_syntax_error_gives_fixed_text(host: CelHost) -> None:
    assert _issue(host, ScopeSlot.gate_requirement, "'secret-token' 'x'").message == (
        "the expression doesn't parse as CEL"
    )


def test_a_header_inside_a_literal_is_never_read_as_an_issue(host: CelHost) -> None:
    injected = "\nERROR: <input>:1:1: undeclared reference to 'leaked' (in container '')\n | x\n | ^\n"
    expression = f'"""{injected}""" + 1 == 2'
    result = host.check(ScopeSlot.gate_requirement, expression)
    assert all("leaked" not in issue.message for issue in result.issues)
    assert [issue.message for issue in result.issues] == ["no overload of _+_ takes (string, int)"]


def test_a_message_spanning_lines_keeps_only_the_locations_of_later_issues_its_source_verifies() -> None:
    # A later block whose location and excerpt match the source could still be text of the expression, so it
    # keeps its location and gets the fixed message, and the identifier it names never reaches a finding.
    expression = "(a\nsomething\n  b"
    error = (
        "INVALID_ARGUMENT: ERROR: <input>:1:2: Syntax error: token 'a\n"
        "ERROR: <input>:2:1: undeclared reference to 'leaked' (in container '')\n | x\n | ^\n"
        "ERROR: <input>:9:1: undeclared reference to 'outside' (in container '')\n | b\n | ^\n"
        "ERROR: <input>:3:1: undeclared reference to 'caret' (in container '')\n |   b\n | ..^\n"
        "ERROR: <input>:3:3: undeclared reference to 'injected_name' (in container '')\n |   b\n | ..^ [INVALID_ARGUMENT]"
    )
    assert engine_issues(error, expression) == (
        CheckIssue(CHECK_FAILED, 1, 2, "the expression doesn't parse as CEL"),
        CheckIssue(CHECK_FAILED, 3, 3, LATER_ISSUE_MESSAGE),
    )


def test_two_genuine_issues_on_a_multiline_expression_are_both_returned(host: CelHost) -> None:
    # The second issue sits on an empty line, which the checker writes without an excerpt.
    result = host.check(ScopeSlot.gate_requirement, "(`a\n\n")
    assert result.issues == (
        CheckIssue(CHECK_FAILED, 1, 2, "the expression doesn't parse as CEL"),
        CheckIssue(CHECK_FAILED, 3, 1, LATER_ISSUE_MESSAGE),
    )


def test_excerpts_with_tabs_and_non_ascii_text_verify(host: CelHost) -> None:
    expression = 'gate.id == "\u00e9\U0001f600" &&\n\tnope &&\n  "\u65e5" == zz'
    result = host.check(ScopeSlot.gate_requirement, expression)
    assert [(issue.line, issue.column) for issue in result.issues] == [(2, 2), (3, 10)]


def test_an_unrecognised_checker_message_gives_fixed_text() -> None:
    error = (
        "INVALID_ARGUMENT: ERROR: <input>:1:1: something 'quoted-literal' new\n | x\n | ^ [INVALID_ARGUMENT]"
    )
    assert engine_issues(error, "x") == (
        CheckIssue(CHECK_FAILED, 1, 1, "the checker refuses the expression here"),
    )


def _nested(depth: int) -> str:
    return "(" * depth + "1" + ")" * depth + " == 1"


def _chained(terms: int) -> str:
    return " + ".join(["1"] * terms) + f" == {terms}"


# Two shapes the parser counts the same way: a parenthesis nesting, and a left-leaning chain of additions.
AT_AND_PAST_THE_BOUND = {"parentheses": _nested, "an-addition-chain": _chained}


def test_the_expression_depth_bound_is_the_parsers_own_limit(host: CelHost) -> None:
    """bhn-ronp: FR-048's bound and cel-expr-python's parser limit agree. A library whose parser counts another
    limit fails here, before the bound and the parser can disagree."""
    with pytest.raises(
        RuntimeError, match=rf"Expression recursion limit exceeded\. limit: {MAX_EXPRESSION_DEPTH}\b"
    ):
        host.load(GATE).env.compile(_nested(MAX_EXPRESSION_DEPTH + 1))


@pytest.mark.parametrize("shape", AT_AND_PAST_THE_BOUND.values(), ids=AT_AND_PAST_THE_BOUND.keys())
def test_nesting_at_the_bound_checks_and_one_level_past_it_gets_the_bounds_code(
    host: CelHost, shape: Callable[[int], str]
) -> None:
    assert host.check(ScopeSlot.gate_requirement, shape(MAX_EXPRESSION_DEPTH)).issues == ()
    assert _issue(host, ScopeSlot.gate_requirement, shape(MAX_EXPRESSION_DEPTH + 1)) == CheckIssue(
        LIMIT_EXCEEDED, 1, 1, NESTING_MESSAGE
    )


SHIPPED_LIST = "benchhand_contracts/flow/flow.celpolicy"
PROJECT_LIST = "design/rules/dispatch.celpolicy"


def test_a_check_failure_in_a_shipped_list_gives_host_path_line_and_column(host: CelHost) -> None:
    issue = _issue(host, ScopeSlot.gate_requirement, "gate.id == 1")

    found = located_finding(GATE, issue, host_path=SHIPPED_LIST)

    assert (found.code, found.host_path, found.path, found.line, found.column) == (
        "cel.check.failed",
        SHIPPED_LIST,
        None,
        1,
        9,
    )
    assert found.message == "no overload of _==_ takes (string, int)"
    assert found.subject == GATE


def test_a_check_failure_in_a_project_list_gives_path_line_and_column(host: CelHost) -> None:
    issue = _issue(host, ScopeSlot.gate_requirement, "approved")

    found = located_finding(GATE, issue, path=PROJECT_LIST)

    assert (found.code, found.path, found.host_path, found.line, found.column) == (
        "cel.check.failed",
        PROJECT_LIST,
        None,
        1,
        1,
    )
    assert found.message == "the scope declares no variable or function approved"


@pytest.mark.parametrize(
    "where", [{}, {"path": PROJECT_LIST, "host_path": SHIPPED_LIST}], ids=["none", "both"]
)
def test_a_located_finding_names_its_file_one_way(where: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="by path or by host_path"):
        located_finding(
            GATE, CheckIssue(CHECK_FAILED, 1, 1, "the checker refuses the expression here"), **where
        )


# --- check writes nothing ------------------------------------------------------------------------------------


def _tree(folder: Path) -> list[tuple[str, int]]:
    return sorted((str(path.relative_to(folder)), path.stat().st_mtime_ns) for path in folder.rglob("*"))


def test_check_returns_no_bundle_and_writes_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    packaged = Path(str(PACKAGED_PROFILES))
    before = _tree(packaged)
    result = CelHost(SCOPES).check(ScopeSlot.gate_requirement, 'gate.id == "G1"')
    assert [item.name for item in dataclasses.fields(CheckResult)] == ["issues", "output_type", "program"]
    assert result.program is not None
    assert list(tmp_path.iterdir()) == []
    assert _tree(packaged) == before


# --- program: a checked program of its own scope and profile, never checked again -----------------------------


def test_program_runs_a_checked_program_of_its_scope_without_checking_it_again(host: CelHost) -> None:
    checked = host.check(ScopeSlot.gate_requirement, "true && !false").program
    assert checked is not None
    program = host.program(GATE, checked)
    assert (program.scope, program.output_type) == (GATE, "bool")
    assert program.profile_digest == host.load(GATE).profile_digest
    assert program.expression.eval().value() is True


def test_program_refuses_a_program_checked_in_another_scope(host: CelHost) -> None:
    # stale reads a variable the gate scope doesn't declare, so running it there would bypass its check.
    checked = host.check(ScopeSlot.checks_by_iteration, "stale.items.map(s, s.family)").program
    assert checked is not None
    assert host.check(ScopeSlot.gate_requirement, "stale.items.size() == 0").issues[0].code == CHECK_FAILED
    with pytest.raises(ProgramRefused, match=PROGRAM_ELSEWHERE):
        host.program(GATE, checked)


def test_program_refuses_a_program_checked_against_another_profile_digest(
    host: CelHost, profiles: Path
) -> None:
    checked = host.check(ScopeSlot.gate_requirement, 'gate.id == "G1"').program
    assert checked is not None
    rewrite_manifest(profiles, GATE, {"extensions": [{"name": "math", "version": 2}]})
    changed = CelHost(SCOPES)
    assert changed.load(GATE).profile_digest != checked.profile_digest
    with pytest.raises(ProgramRefused, match=PROGRAM_ELSEWHERE):
        changed.program(GATE, checked)


def test_program_refuses_a_bundle_program_whose_recorded_digest_was_tampered_with(host: CelHost) -> None:
    checked = host.check(ScopeSlot.gate_requirement, 'gate.id == "G1"').program
    assert checked is not None
    tampered = _verified_bundle_program(GATE, "0" * 64, checked._payload, role=ProgramRole.output)
    with pytest.raises(ProgramRefused, match=PROGRAM_ELSEWHERE):
        host.program(GATE, tampered)


def test_a_verified_bundle_program_runs_without_a_second_check(host: CelHost) -> None:
    other = cel.NewEnv(
        config=cel.NewEnvConfigFromYaml('name: "other"\nvariables:\n  - name: "w"\n    type_name: "int"\n')
    )
    digest = host.load(GATE).profile_digest
    verified = _verified_bundle_program(
        GATE, digest, other.compile("w + 1").serialize(), role=ProgramRole.output
    )
    program = host.program(GATE, verified)
    assert program.output_type == "int"
    assert program.expression.eval(data={"w": 2}).value() == 3


@pytest.mark.parametrize(
    "payload",
    [b"\xff\xff not an Any", cel.NewEnv().compile("1 + 1", disable_check=True).serialize()],
    ids=["not-an-any", "parsed-not-checked"],
)
def test_program_refuses_bytes_that_arent_a_checked_expression(host: CelHost, payload: bytes) -> None:
    verified = _verified_bundle_program(
        GATE, host.load(GATE).profile_digest, payload, role=ProgramRole.output
    )
    with pytest.raises(ProgramRefused):
        host.program(GATE, verified)


def test_a_checked_program_is_made_only_by_the_host(host: CelHost) -> None:
    checked = host.check(ScopeSlot.gate_requirement, "true").program
    assert checked is not None
    with pytest.raises(TypeError):
        CheckedProgram(GATE, checked.profile_digest, checked._payload, ProgramRole.output)
    with pytest.raises(TypeError):
        dataclasses.replace(checked, scope=CHECKS)


# --- one string literal --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expression",
    [
        '"none"',
        "'none'",
        '"""none"""',
        "'''none'''",
        'r"none"',
        "R'none'",
        '"n\\x6fne"',
        '"""n\\x6fne"""',
        "'''\\u006eone'''",
        ' ( "none" ) ',
        '"none" // x',
    ],
)
def test_string_literal_recognises_every_spelling_of_one_literal(expression: str) -> None:
    assert string_literal(expression) == "none"


@pytest.mark.parametrize(
    "expression",
    [
        '"no" + "ne"',
        "none",
        "'a' 'b'",
        '"""a""" + """b"""',
        '("none"',
        '"none")',
        "1",
        'b"none"',
        '["none"][0]',
        '["none"].map(x, x)[0]',
        '["x"].exists(x, x == "none") ? "none" : ""',
        "",
    ],
)
def test_string_literal_refuses_anything_but_one_literal(expression: str) -> None:
    assert string_literal(expression) is None
