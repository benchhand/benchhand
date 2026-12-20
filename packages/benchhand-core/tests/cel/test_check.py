# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""CelHost.check and CelHost.program (spec 002, FR-025, FR-026, FR-049; SC-001), the string literal of a
rule-list output, and the load-time check of a part's design-parameter rules (FR-044)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts import schema_at
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.record.part_schema import Part
from benchhand_contracts.validation import violations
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
    EVAL_UNKNOWN,
    LATER_ISSUE_MESSAGE,
    LIMIT_EXCEEDED,
    NESTING_MESSAGE,
    PARAMETERS_DIMENSION_MISMATCH,
    PARAMETERS_RULE_FAILED,
    PARAMETERS_UNRESOLVED_READ,
)
from benchhand_core.cel.host import (
    PACKAGED_PROFILES,
    PROGRAM_ELSEWHERE,
    SLOT_OUTPUT_TYPES,
    ProgramRole,
    _verified_bundle_program,
    engine_issues,
)
from benchhand_core.cel.limits import MAX_AUTHORED_TEXT_BYTES, MAX_EXPRESSION_DEPTH
from benchhand_core.cel.parameters import ParameterRulesCheck, check_parameter_rules
from cel_expr_python import cel

from .conftest import GATE, TEST_PART, generated_host, rewrite_manifest

CHECKS = "rule_list.checks_by_iteration"
GATE_TYPE = "benchhand.contracts.flow.activation.GateFacts"
PART_TYPE = "benchhand.contracts.record.part.Part"
SELECTOR = "flow.reapproval_scope"
PART_SCHEMA = "https://benchhand.github.io/benchhand/contracts/record/part.schema.json"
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


# --- the rules across a part's design parameters (FR-044, FR-049) ------------------------------------------


PN = "TST-0001"
PART_FILE = "design/parts/TST-0001/part.yaml"
GUARDS = (
    "has(part.parameters.boss_diameter.default.value) && has(part.parameters.hole_diameter.default.value) && "
)
BOSS_WALL = GUARDS + (
    "part.parameters.boss_diameter.default.value - part.parameters.hole_diameter.default.value >= 4.0"
)
BOSS_WALL_MESSAGE = "The boss wall around the hole is under 2 mm: widen the boss or shrink the hole"
ANGLE_GUARDS = (
    "has(part.parameters.hole_diameter.default.value) && has(part.parameters.draft_angle.default.value) && "
)


def _quantity(value: float, units: str) -> dict[str, object]:
    return {"value": value, "units": units}


def _parameter(default: float, low: float, high: float, units: str, description: str) -> dict[str, object]:
    return {
        "description": description,
        "default": _quantity(default, units),
        "min": _quantity(low, units),
        "max": _quantity(high, units),
        "role": "editable",
    }


def _part(rules: dict[str, dict[str, str]], **parameters: dict[str, object]) -> Part:
    """A synthetic made part with a hole in a boss: a 5 mm hole, a 0.012 m boss and a 3 deg draft, unless
    ``parameters`` replaces one, and ``rules``."""
    stated = {
        "hole_diameter": _parameter(5, 3, 8, "mm", "Diameter of the pivot hole"),
        "boss_diameter": _parameter(0.012, 0.01, 0.02, "m", "Outside diameter of the boss around the hole"),
        "draft_angle": _parameter(3, 1, 5, "deg", "Draft of the boss's outer wall"),
    }
    record = {
        "PN": PN,
        "rev": "X1",
        "title": "Pivot plate",
        "material": "PETG",
        "process": "fdm",
        "finish": "As printed",
        "mass_target": 20,
        "make_buy": "make",
        "parameters": stated | parameters,
        "parameter_rules": rules,
    }
    assert violations(PART_SCHEMA, record) == []
    return Part.model_validate(record)


def _rule(condition: str, message: str = BOSS_WALL_MESSAGE) -> dict[str, str]:
    return {"condition": condition, "message": message}


def _codes(check: ParameterRulesCheck) -> list[str]:
    return [finding.code for finding in check.findings]


class Test_design_parameters:  # named so that `-k design_parameters` selects these cases (bead bhn-fale)
    def test_rule_holds(self) -> None:
        # The 12 mm boss around the 5 mm hole leaves a 3.5 mm wall: 12 - 5 >= 4.
        check = check_parameter_rules(_part({"boss_wall": _rule(BOSS_WALL)}))
        assert check == ParameterRulesCheck((), False)

    def test_rule_false(self) -> None:
        thin = GUARDS + (
            "part.parameters.boss_diameter.default.value - part.parameters.hole_diameter.default.value >= 8.0"
        )
        check = check_parameter_rules(
            _part({"boss_wall": _rule(thin), "boss_fits": _rule(BOSS_WALL, "unused")})
        )
        assert check.refused is False, "a false rule reports its error and the load goes on"
        (finding,) = check.findings
        assert finding.model_dump(mode="json", exclude_none=True) == {
            "code": PARAMETERS_RULE_FAILED,
            "severity": "error",
            "path": PART_FILE,
            "pointer": "/parameter_rules/boss_wall/condition",
            "subject": PN,
            "message": (
                f"part {PN}, rule boss_wall: {BOSS_WALL_MESSAGE} (parameters read: boss_diameter, hole_diameter)"
            ),
        }

    def test_rule_false_text(self) -> None:
        secret = "sk-live-7f3a9c2e11d04b6a"
        message = "\x1b[31mBoss wall too thin\n" + "A" * 2000
        part = _part(
            {
                "boss_wall": _rule(BOSS_WALL, message),
                "unknown": _rule("has(part.parameters.missing.default.value)"),
            },
            hole_diameter=_parameter(9.8765, 3, 10, "mm", f"Diameter of the pivot hole {secret}"),
        )
        check = check_parameter_rules(part)
        mismatch = check_parameter_rules(
            _part(
                {
                    "mixed": _rule(
                        ANGLE_GUARDS
                        + "part.parameters.hole_diameter.default.value > part.parameters.draft_angle.default.value"
                    )
                },
                hole_diameter=_parameter(9.8765, 3, 10, "mm", f"Diameter of the pivot hole {secret}"),
            )
        )
        assert _codes(check) == [PARAMETERS_RULE_FAILED, EVAL_UNKNOWN]
        assert _codes(mismatch) == [PARAMETERS_DIMENSION_MISMATCH]
        dumped = [f.model_dump_json() for f in (*check.findings, *mismatch.findings)]
        for text in dumped:
            assert secret not in text
            assert "9.8765" not in text and "98765" not in text
            assert "12.0" not in text and "0.012" not in text
        authored = "\\x1b[31mBoss wall too thin\\n" + "A" * 996
        assert len(authored.encode("utf-8")) == MAX_AUTHORED_TEXT_BYTES == 1024
        assert check.findings[0].message == (
            f"part {PN}, rule boss_wall: {authored} (parameters read: boss_diameter, hole_diameter)"
        )
        assert "\x1b" not in check.findings[0].message and "\n" not in check.findings[0].message

    @pytest.mark.parametrize(
        ("operation", "expression"),
        [
            (
                "compare",
                "part.parameters.hole_diameter.default.value < part.parameters.draft_angle.default.value",
            ),
            (
                "add",
                "part.parameters.hole_diameter.default.value + part.parameters.draft_angle.default.value > 10.0",
            ),
        ],
    )
    def test_dimension_mismatch(self, operation: str, expression: str) -> None:
        check = check_parameter_rules(
            _part({"draft_clear": _rule(ANGLE_GUARDS + expression), "boss_wall": _rule(BOSS_WALL)})
        )
        assert check.refused is True, f"a rule that mixes dimensions ({operation}) stops the load"
        (finding,) = check.findings
        assert (finding.code, finding.path, finding.pointer, finding.subject) == (
            PARAMETERS_DIMENSION_MISMATCH,
            PART_FILE,
            "/parameter_rules/draft_clear/condition",
            PN,
        )
        assert finding.message == (
            f"part {PN}, rule draft_clear: the condition compares, adds or subtracts values of different "
            "dimensions: hole_diameter against draft_angle"
        )

    @pytest.mark.parametrize(
        ("expression", "sides"),
        [
            ("(HOLE > 1.0 ? HOLE : ANGLE) > 0.0", "hole_diameter against draft_angle"),
            ("math.greatest(HOLE, ANGLE) > 0.0", "hole_diameter against draft_angle"),
            ("HOLE * HOLE > HOLE", "hole_diameter against hole_diameter"),
            ("HOLE / ANGLE > HOLE", "draft_angle, hole_diameter against hole_diameter"),
            (
                'part.parameters[["hole_diameter"][0]].default.?value.orValue(0.0) < HOLE',
                "a parameter read by a computed name against hole_diameter",
            ),
            ("part.parameters.hole_diameter.min.value - ANGLE > 0.0", "hole_diameter against draft_angle"),
        ],
    )
    def test_dimension_mismatch_in_every_form_stops_the_load(self, expression: str, sides: str) -> None:
        hole, angle = (
            "part.parameters.hole_diameter.default.value",
            "part.parameters.draft_angle.default.value",
        )
        guarded = ANGLE_GUARDS + "has(part.parameters.hole_diameter.min.value) && "
        condition = guarded + f"({expression})".replace("HOLE", hole).replace("ANGLE", angle)
        check = check_parameter_rules(_part({"mixed": _rule(condition)}))
        assert (check.refused, _codes(check)) == (True, [PARAMETERS_DIMENSION_MISMATCH])
        assert check.findings[0].message.endswith(f"different dimensions: {sides}")

    @pytest.mark.parametrize(
        "expression",
        [
            "BOSS / HOLE >= 2.0",
            "BOSS * HOLE > HOLE * HOLE",
            "math.abs(BOSS - HOLE) >= 4.0 && ANGLE <= 5.0",
            "math.greatest(BOSS, HOLE) > HOLE && int(BOSS) > int(HOLE)",
            'part.parameters.exists(name, name == "hole_diameter") && [1.0, 2.0].all(x, x < HOLE)',
            "part.parameters.hole_diameter.default.units == part.parameters.draft_angle.default.units || ANGLE > 0.0",
            'part.parameters.all(name, part.parameters[name].role == "editable")',
            '"hole_diameter" in part.parameters && part.parameters.size() == 3 && has(part.parameters.boss_diameter)'
            " && HOLE < BOSS",
        ],
    )
    def test_rules_of_one_dimension_load(self, expression: str) -> None:
        hole, boss = (
            "part.parameters.hole_diameter.default.value",
            "part.parameters.boss_diameter.default.value",
        )
        angle = "part.parameters.draft_angle.default.value"
        condition = (
            GUARDS
            + "has(part.parameters.draft_angle.default.value) && "
            + f"({expression})".replace("HOLE", hole).replace("BOSS", boss).replace("ANGLE", angle)
        )
        assert check_parameter_rules(_part({"same": _rule(condition)})) == ParameterRulesCheck((), False)

    @pytest.mark.parametrize(
        "expression",
        [
            # A 5 mm hole against a 3 deg draft: true, so an alias the check can't follow would pass it.
            "[part.parameters].exists(p, has(p.hole_diameter.default.value) && has(p.draft_angle.default.value)"
            " && p.hole_diameter.default.value > p.draft_angle.default.value)",
            "[part.parameters].all(p, has(p.hole_diameter.default.value) && has(p.draft_angle.default.value)"
            " && p.hole_diameter.default.value > p.draft_angle.default.value)",
            "[part.parameters].map(p, p.hole_diameter.?default.?value.orValue(0.0)).all(x, x > ANGLE)",
            "(ANGLE > 0.0 ? part.parameters : part.parameters).hole_diameter.?default.?value.orValue(0.0) > ANGLE",
            '{"p": part.parameters}["p"].hole_diameter.?default.?value.orValue(0.0) > ANGLE',
            "[part].exists(q, q.parameters.hole_diameter.?default.?value.orValue(0.0)"
            " > q.parameters.draft_angle.?default.?value.orValue(0.0))",
            'part.?parameters.value()["hole_diameter"].?default.?value.orValue(0.0) > ANGLE',
            # A parameter's value in a list, a map or a message: the check can't follow it out of one.
            '[{"reading": HOLE}][0].reading > ANGLE',
            "{int(HOLE): true}.exists(k, k > int(ANGLE))",
            '{"reading": HOLE}.reading > ANGLE',
            "[HOLE, BOSS][0] > 1.0",
            "[HOLE].exists(x, x > ANGLE)",
            "{int(HOLE): 1}.size() == 1",
            "google.protobuf.DoubleValue{value: HOLE} > 1.0",
            "part.parameters.map(name, HOLE).size() == 3",
            'dyn(part.parameters.hole_diameter).exists(field, field == "default")',
        ],
        ids=[
            "exists",
            "all",
            "map",
            "ternary",
            "map-literal",
            "part-alias",
            "optional-select",
            "list-of-map-field",
            "map-key-range",
            "map-value",
            "list-element",
            "list-range",
            "map-key",
            "message-field",
            "map-macro",
            "parameter-range",
        ],
    )
    def test_reads_the_check_cant_follow_stop_the_load(self, expression: str) -> None:
        hole, boss, angle = (
            "part.parameters.hole_diameter.default.value",
            "part.parameters.boss_diameter.default.value",
            "part.parameters.draft_angle.default.value",
        )
        condition = (
            GUARDS
            + "has(part.parameters.draft_angle.default.value) && "
            + f"({expression})".replace("HOLE", hole).replace("BOSS", boss).replace("ANGLE", angle)
        )
        check = check_parameter_rules(_part({"aliased": _rule(condition), "boss_wall": _rule(BOSS_WALL)}))
        assert check.refused is True, "a read the check can't follow fails closed: the load stops"
        (finding,) = check.findings
        assert (finding.code, finding.path, finding.pointer, finding.subject) == (
            PARAMETERS_UNRESOLVED_READ,
            PART_FILE,
            "/parameter_rules/aliased/condition",
            PN,
        )
        assert finding.message == (
            f"part {PN}, rule aliased: the condition puts a parameter's value, part or part.parameters where the "
            "dimension check can't follow it"
        )
        assert finding.action is not None and "don't put it in a list, map or message" in finding.action

    def test_rule_unknown(self) -> None:
        # The rule reads a parameter the part doesn't state, so its evaluation fails: UNKNOWN, never a pass.
        check = check_parameter_rules(
            _part(
                {
                    "vent": _rule("has(part.parameters.vent_diameter.default.value)"),
                    "boss_wall": _rule(BOSS_WALL),
                }
            )
        )
        assert check.refused is False
        (finding,) = check.findings
        assert (finding.code, finding.pointer, finding.message) == (
            EVAL_UNKNOWN,
            "/parameter_rules/vent/condition",
            f"part {PN}, rule vent: the evaluation read a map key that the map doesn't hold",
        )

    def test_canonical_units(self) -> None:
        # The boss is stated in m and the hole in mm. Read in mm, the boss is 12, which a rule compares with the
        # hole and with literals in mm; read as stated (0.012) the first two would fail and the third pass.
        boss = "part.parameters.boss_diameter.default.value"
        hole = "part.parameters.hole_diameter.default.value"
        check = check_parameter_rules(
            _part(
                {
                    "wider": _rule(f"{GUARDS}{boss} > {hole}"),
                    "twelve": _rule(f"{GUARDS}{boss} == 12.0 && {hole} == 5.0"),
                    "under_one": _rule(f"{GUARDS}{boss} < 1.0", "the boss is under 1 mm"),
                }
            )
        )
        assert [(f.code, f.pointer) for f in check.findings] == [
            (PARAMETERS_RULE_FAILED, "/parameter_rules/under_one/condition")
        ]

    def test_part_rules_contract(self) -> None:
        part = schema_at(PART_SCHEMA)
        assert part["x-version"] == "2.1.0"
        assert part["properties"]["parameter_rules"] == {
            "type": "object",
            "additionalProperties": {"$ref": "#/$defs/parameter_rule"},
            "propertyNames": {"$ref": "common.schema.json#/$defs/semantic_id"},
            "description": part["properties"]["parameter_rules"]["description"],
        }
        rule = schema_at(f"{PART_SCHEMA}#/$defs/parameter_rule")
        assert rule["required"] == ["condition", "message"]
        assert rule["properties"]["condition"]["$ref"].endswith("common/cel.schema.json#/$defs/CelExpression")
        stated = _part({"boss_wall": _rule(BOSS_WALL)}).model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        assert violations(PART_SCHEMA, stated) == []
        for rules in (
            {"boss_wall": {"condition": BOSS_WALL}},
            {"boss_wall": {"message": BOSS_WALL_MESSAGE}},
            {"boss_wall": _rule("")},
            {"boss_wall": _rule(BOSS_WALL) | {"severity": "warning"}},
            {"Boss-Wall": _rule(BOSS_WALL)},
        ):
            assert violations(PART_SCHEMA, stated | {"parameter_rules": rules}) != [], rules
