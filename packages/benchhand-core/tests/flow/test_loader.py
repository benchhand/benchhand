# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow loader on flow.toml (design-v8.7 section 5, Flow graph; M2.13), through its public `load_flow` and
spec 002's real typed CEL host. Each acceptance sentence of the bead has its own test: a failure gives one finding
with its path, line, column and caret, and every other part of the file is still checked."""

from __future__ import annotations

import pytest
from benchhand_core.config import in_force
from benchhand_core.config.limits import resolve_limits
from benchhand_core.flow import findings
from benchhand_core.flow.cel import CelHostUnavailable, HostFlowCel
from benchhand_core.flow.definition import FlowLoad, LoadIssue
from benchhand_core.flow.limits import FlowLimits
from benchhand_core.flow.loader import load_flow
from benchhand_core.record.formats import MAX_TEXT_BYTES

SECRET = "hunter2-sensitive"  # gitleaks:allow (a synthetic sensitive literal the findings must never show)
CHECKS = frozenset(
    {
        "schema",
        "references",
        "readback",
        "mass_target",
        "save_checks",
        "build_checks",
        "fdm.enclosure",
        "fdm.fits",
    }
)
RULE_FILES = frozenset({"rules/fidelity.cel.toml"})

TWO_STAGES = """\
[[stages]]
id = "one"
title = "One"
phase = "develop"
guides = {}
outputs = []

[[stages]]
id = "two"
title = "Two"
phase = "develop"
guides = {}
outputs = []

[[transitions]]
from = "one"
to = "two"
"""
CONDITION = """
[[transitions.when]]
cel = "record.requirements.size() > 0"
message = "no requirement is written yet"
next = "record.edit(requirements.toml)"
"""


@pytest.fixture(scope="module")
def cel() -> HostFlowCel:
    return HostFlowCel()


def _load(cel: HostFlowCel, text: str, *, limits: FlowLimits | None = None) -> FlowLoad:
    return load_flow(
        text.encode(), cel=cel, checks=CHECKS, rule_exists=lambda path: path in RULE_FILES, limits=limits
    )


def _only(load: FlowLoad, code: str) -> LoadIssue:
    found = [issue for issue in load.issues if issue.code == code]
    assert len(found) == 1, load.issues
    return found[0]


def _codes(load: FlowLoad) -> list[str]:
    return [issue.code for issue in load.issues]


def test_a_flow_with_stages_transitions_and_a_condition_loads_with_its_checked_program(
    cel: HostFlowCel,
) -> None:
    load = _load(cel, TWO_STAGES + CONDITION)
    assert load.issues == ()
    assert load.flow is not None
    assert [stage.id for stage in load.flow.flow.stages or ()] == ["one", "two"]
    assert load.flow.shipped is False
    assert [expression.pointer for expression in load.flow.expressions] == ["/transitions/0/when/0/cel"]
    assert load.flow.program("/transitions/0/when/0/cel") is not None
    with pytest.raises(KeyError):
        load.flow.program("/transitions/0/when/1/cel")


def test_a_transition_to_an_unknown_stage_gives_one_finding_and_the_rest_is_still_checked(
    cel: HostFlowCel,
) -> None:
    text = TWO_STAGES.replace('to = "two"', 'to = "three"') + CONDITION.replace(
        "record.requirements", "record.nope"
    )
    load = _load(cel, text)
    unknown = _only(load, findings.TRANSITION_UNKNOWN_STAGE)
    assert (unknown.file, unknown.pointer, unknown.line, unknown.column) == (
        "flow.toml",
        "/transitions/0/to",
        17,
        1,
    )
    assert unknown.caret == "^"
    # The condition of the same transition is still checked.
    assert _only(load, findings.EXPRESSION).pointer == "/transitions/0/when/0/cel"
    assert load.flow is None


def test_a_duplicate_stage_id_gives_one_finding_naming_the_first_line(cel: HostFlowCel) -> None:
    text = TWO_STAGES.replace('id = "two"', 'id = "one"')
    load = _load(cel, text)
    duplicate = _only(load, findings.DUPLICATE_STAGE)
    assert (duplicate.pointer, duplicate.line, duplicate.column) == ("/stages/1/id", 9, 1)
    assert duplicate.message == "another stage has this id, at line 2"
    assert duplicate.caret == "^"
    # The transition from "one" to "two" is still checked against the stages: "two" is gone.
    assert _only(load, findings.TRANSITION_UNKNOWN_STAGE).pointer == "/transitions/0/to"


def test_a_condition_that_doesnt_compile_gives_one_finding_at_its_character(cel: HostFlowCel) -> None:
    load = _load(
        cel, TWO_STAGES + CONDITION.replace("record.requirements.size() > 0", "record.requirements.size( > 0")
    )
    issue = _only(load, findings.EXPRESSION)
    assert len(load.issues) == 1
    assert (issue.file, issue.pointer, issue.line, issue.column) == (
        "flow.toml",
        "/transitions/0/when/0/cel",
        20,
        34,
    )
    assert issue.excerpt == "       record.requirements.size( > 0"
    assert issue.caret == " " * 33 + "^"
    assert issue.message == "this condition doesn't check against the flow.condition scope"


def test_a_condition_that_reads_a_field_the_scope_lacks_gives_one_finding_with_a_caret(
    cel: HostFlowCel,
) -> None:
    load = _load(cel, TWO_STAGES + CONDITION.replace("record.requirements", "record.nope"))
    issue = _only(load, findings.EXPRESSION)
    assert (issue.pointer, issue.line, issue.column) == ("/transitions/0/when/0/cel", 20, 14)
    assert issue.excerpt == "       record.nope.size() > 0"
    assert issue.caret == " " * 13 + "^"


def test_a_condition_that_gives_another_type_than_bool_gives_not_bool(cel: HostFlowCel) -> None:
    load = _load(
        cel, TWO_STAGES + CONDITION.replace("record.requirements.size() > 0", "record.requirements.size()")
    )
    issue = _only(load, findings.NOT_BOOLEAN)
    assert (issue.pointer, issue.line, issue.column) == ("/transitions/0/when/0/cel", 20, 8)


def test_no_finding_quotes_a_literal_of_the_condition(cel: HostFlowCel) -> None:
    text = TWO_STAGES + CONDITION.replace(
        'cel = "record.requirements.size() > 0"', f"cel = 'record.requirements.size() > \"{SECRET}\"'"
    )
    load = _load(cel, text)
    issue = _only(load, findings.EXPRESSION)
    assert issue.excerpt == '       record.requirements.size() > "*****************"'
    assert SECRET not in issue.excerpt
    assert SECRET not in issue.finding().message


def test_the_caret_follows_an_escape_and_a_multiline_string(cel: HostFlowCel) -> None:
    escaped = CONDITION.replace(
        '"record.requirements.size() > 0"', '"record.requirements.size() > \\"x\\" + nope"'
    )
    issue = _only(_load(cel, TWO_STAGES + escaped), findings.EXPRESSION)
    assert (issue.line, issue.column) == (20, 35)
    assert issue.caret == " " * 34 + "^"
    multiline = CONDITION.replace(
        'cel = "record.requirements.size() > 0"',
        'cel = """\nrecord.requirements.size() > 0\n  && record.nope"""',
    )
    issue = _only(_load(cel, TWO_STAGES + multiline), findings.EXPRESSION)
    assert (issue.line, issue.column) == (22, 12)
    assert issue.excerpt == "  && record.nope"
    assert issue.caret == " " * 11 + "^"


def test_a_rules_entry_whose_file_is_missing_gives_one_finding(cel: HostFlowCel) -> None:
    text = (
        TWO_STAGES
        + '\n[rules.fidelity]\npath = "rules/fidelity.cel.toml"\n'
        + '\n[rules.rigor]\npath = "rules/rigor.cel.toml"\n'
    )
    issue = _only(_load(cel, text), findings.RULE_FILE_MISSING)
    assert (issue.pointer, issue.line, issue.column) == ("/rules/rigor/path", 23, 1)
    assert issue.caret == "^"


def test_a_check_list_entry_that_names_no_registry_check_gives_check_unknown_id(cel: HostFlowCel) -> None:
    text = '[save]\nchecks = ["schema", "mass_goal"]\n\n[build]\nchecks = ["readback", "fdm.*", "sheet.*"]\n'
    load = _load(cel, text)
    misspelt = [issue for issue in load.issues if issue.code == "check.unknown_id"]
    assert [(issue.pointer, issue.line, issue.column) for issue in misspelt] == [
        ("/save/checks/1", 2, 21),
        ("/build/checks/2", 5, 32),
    ]
    assert [issue.caret for issue in misspelt] == [" " * 20 + "^", " " * 31 + "^"]


def test_a_flow_with_only_check_lists_takes_the_shipped_stages(cel: HostFlowCel) -> None:
    load = _load(cel, '[save]\nchecks = ["schema", "references"]\n')
    assert load.issues == ()
    assert load.flow is not None and load.flow.shipped is True
    stages = [stage.id for stage in load.flow.flow.stages or ()]
    assert stages[0] == "ground" and stages[-1] == "release" and len(stages) == 13
    assert len(load.flow.flow.transitions or ()) == 12
    assert load.flow.flow.save is not None and load.flow.flow.save.checks == ["schema", "references"]


def test_transitions_without_stages_are_refused_rather_than_dropped(cel: HostFlowCel) -> None:
    text = '[[transitions]]\nfrom = "ground"\nto = "intent"\n'
    issue = _only(_load(cel, text), findings.TRANSITIONS_WITHOUT_STAGES)
    assert (issue.pointer, issue.line, issue.column) == ("/transitions/0", 1, 1)


def test_a_value_that_breaks_the_contract_gives_one_finding_and_the_rest_is_checked(cel: HostFlowCel) -> None:
    text = TWO_STAGES.replace('title = "One"\n', "") + CONDITION.replace("record.requirements", "record.nope")
    load = _load(cel, text)
    contract = _only(load, findings.CONTRACT)
    assert (contract.pointer, contract.line) == ("/stages/0", 1)
    assert "lacks title" in contract.message
    assert _only(load, findings.EXPRESSION).pointer == "/transitions/0/when/0/cel"


def test_every_shipped_stage_has_its_phase_and_none_sits_outside_the_five(cel: HostFlowCel) -> None:
    load = _load(cel, '[save]\nchecks = ["schema"]\n')
    assert load.flow is not None and load.flow.shipped is True
    phases = {stage.id: stage.phase.value for stage in load.flow.flow.stages or ()}
    assert phases == {
        "ground": "brief",
        "intent": "brief",
        "specify": "brief",
        "concept": "design",
        "layout": "design",
        "parts": "develop",
        "detail": "develop",
        "bom": "develop",
        "analysis": "develop",
        "critique": "develop",
        "reconcile": "develop",
        "design_freeze": "issue",
        "release": "issue",
    }


@pytest.mark.parametrize(
    ("replacement", "pointer", "words"),
    [("", "/stages/0", "lacks phase"), ('phase = "prototype"\n', "/stages/0/phase", "breaks its contract")],
    ids=["none", "outside-the-five"],
)
def test_a_stage_with_no_phase_or_one_outside_the_five_is_refused_by_the_contract(
    cel: HostFlowCel, replacement: str, pointer: str, words: str
) -> None:
    text = TWO_STAGES.replace('phase = "develop"\n', replacement, 1)
    load = _load(cel, text)
    contract = _only(load, findings.CONTRACT)
    assert load.flow is None
    assert (contract.pointer, contract.line) == (pointer, 1 if pointer == "/stages/0" else 4)
    assert words in contract.message


def test_text_that_isnt_toml_gives_one_finding_at_its_position_and_nothing_else(cel: HostFlowCel) -> None:
    load = _load(cel, f'[save]\nchecks = ["{SECRET}"\n')
    assert [(issue.code, issue.file, issue.line, issue.column) for issue in load.issues] == [
        ("save.invalid", "flow.toml", 2, 30)
    ]
    assert SECRET not in load.issues[0].message
    assert load.flow is None


def test_bytes_that_arent_utf8_give_one_finding_at_the_bad_byte(cel: HostFlowCel) -> None:
    load = load_flow(b'[save]\nchecks = ["\xff"]\n', cel=cel, checks=CHECKS, rule_exists=lambda path: False)
    assert [(issue.code, issue.line, issue.column) for issue in load.issues] == [("save.invalid", 2, 12)]


def test_a_file_over_the_text_cap_is_refused_before_it_is_parsed(cel: HostFlowCel) -> None:
    raw = b"# " + b"x" * MAX_TEXT_BYTES
    load = load_flow(raw, cel=cel, checks=CHECKS, rule_exists=lambda path: False)
    assert [(issue.code, issue.line) for issue in load.issues] == [(findings.LIMIT_EXCEEDED, None)]


def test_one_load_reports_at_most_its_issue_bound(cel: HostFlowCel) -> None:
    entries = ", ".join(f'"nope{number}"' for number in range(5))
    load = _load(cel, f"[save]\nchecks = [{entries}]\n", limits=FlowLimits(max_issues=3))
    assert [issue.code for issue in load.issues] == ["check.unknown_id"] * 3 + [findings.TOO_MANY_ISSUES]
    assert load.issues[-1].message.startswith("2 more issues")


def test_the_issue_bound_in_force_for_the_call_is_the_loads_bound(cel: HostFlowCel) -> None:
    entries = ", ".join(f'"nope{number}"' for number in range(5))
    text = f"[save]\nchecks = [{entries}]\n"

    with in_force.in_force(resolve_limits([], {"flow.max_issues": 2})):
        bounded = load_flow(text.encode(), cel=cel, checks=CHECKS, rule_exists=lambda path: False)
    unbounded = load_flow(text.encode(), cel=cel, checks=CHECKS, rule_exists=lambda path: False)

    assert [issue.code for issue in bounded.issues] == ["check.unknown_id"] * 2 + [findings.TOO_MANY_ISSUES]
    assert [issue.code for issue in unbounded.issues] == ["check.unknown_id"] * 5


def test_an_excerpt_is_cut_to_the_excerpt_bound_in_force_for_the_call(cel: HostFlowCel) -> None:
    text = TWO_STAGES + CONDITION.replace("record.requirements", "record.nope")

    with in_force.in_force(resolve_limits([], {"flow.excerpt_max_chars": 10})):
        cut = _only(_load(cel, text), findings.EXPRESSION)
    whole = _only(_load(cel, text), findings.EXPRESSION)

    assert whole.excerpt == "       record.nope.size() > 0"
    assert cut.excerpt is not None
    assert len(cut.excerpt) <= 10
    assert cut.excerpt in whole.excerpt
    assert cut.caret.index("^") < len(cut.excerpt) + 1


def test_without_a_checker_of_record_no_flow_loads() -> None:
    load = load_flow(
        (TWO_STAGES + CONDITION).encode(),
        cel=CelHostUnavailable(),
        checks=CHECKS,
        rule_exists=lambda path: False,
    )
    assert [issue.code for issue in load.issues] == [findings.CEL_UNAVAILABLE]
    assert load.flow is None


def test_a_finding_carries_its_position_into_the_blocking_finding(cel: HostFlowCel) -> None:
    load = _load(cel, TWO_STAGES.replace('to = "two"', 'to = "three"'))
    (finding,) = load.findings()
    assert (finding.code, finding.path, finding.pointer, finding.line, finding.column) == (
        findings.TRANSITION_UNKNOWN_STAGE,
        "flow.toml",
        "/transitions/0/to",
        17,
        1,
    )
    assert finding.severity.value == "error"
