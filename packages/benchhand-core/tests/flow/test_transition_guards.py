# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What `transition` refuses or writes in one transaction: ordered commits, a hand-edited stage, assembly budgets, gates on two edges and the step functions' size (FR-060, FR-072)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import (
    DesignDecision,
    MigratedGate,
    Status1,
)
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow import (
    transition_approval,
    transition_checks,
    transition_edges,
    transition_load,
    transition_state,
)
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.transition import (
    stage_findings,
    transition,
    unapproved_edges,
)
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.model import Decision
from benchhand_core.record.store import decision_from_text
from record.evidence.conftest import build
from record.test_assembly_budget import nest_a_deep_chain

from .transition_support import (
    POLICY_FILE,
    PRODUCT,
    _approval_request,
    _approve_gates_before_bom,
    _at,
    _bom_edge_flow,
    _decide,
    _decision,
    _derive,
    _edited_flow,
    _project,
    _refused_with,
    _stage_of,
    _staged_record,
    _state,
    _two_edges_through_detail,
    _written,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture


def test_an_ordered_commit_whose_id_moved_writes_none_of_its_decisions(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    boundary = _state(lamp_arm, intent_flow).boundary
    first = _decision_text(lamp_arm, 11, "intent")
    second = _decision_text(lamp_arm, 12, "intent")
    before = _project(lamp_arm)

    with boundary.write([PRODUCT]) as session:
        moved = session.commit_ordered([first, second], {}, ["DR-011", "DR-013"])

    assert moved.decision_id is None
    assert [f.code for f in moved.findings] == ["flow.write.conflict"]
    assert _project(lamp_arm) == before

    with boundary.write([PRODUCT]) as session:
        written = session.commit_ordered([first, second], {}, ["DR-011", None])

    assert (written.decision_id, written.findings) == ("DR-012", ())
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-011-intent-approved.md",
        "design/decisions/DR-012-intent-approved.md",
        "design/decisions/index.md",
    ]
    index = (lamp_arm / "design/decisions/index.md").read_text(encoding="utf-8")
    assert "[DR-011]" in index and "[DR-012]" in index


def test_an_ordered_commit_refuses_a_design_decision_with_a_migrated_gate_trace_as_commit_does(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    boundary = _state(lamp_arm, intent_flow).boundary
    front = DesignDecision(
        id="DR-012", kind="design", title="A prototype gate", date="2026-11-20", status=Status1.accepted,
        migrated_gate=MigratedGate(from_=Stage.layout, to=Stage.parts),
    )  # fmt: skip
    traced = Decision(slug="a-prototype-gate", front=front, body="A prototype gate.\n")
    before = _project(lamp_arm)

    with boundary.write([PRODUCT]) as session:
        refused = session.commit_ordered([_decision_text(lamp_arm, 11, "intent"), traced], {}, [None, None])

    assert refused.decision_id is None
    assert [f.code for f in refused.findings] == ["flow.write.migrated_gate"]
    assert _project(lamp_arm) == before


def _decision_text(root: Path, number: int, gate: str) -> Decision:
    """The gate decision `_decide` would write, as a Decision, without writing it."""
    _decide(root, number, gate, "approved", transition={"from": "intent", "to": "specify"})
    [path] = (root / "design" / "decisions").glob(f"DR-{number:03d}-*.md")
    found = decision_from_text(path.name, path.read_text(encoding="utf-8"))
    path.unlink()
    return found


def test_a_provisional_step_on_main_is_refused_until_its_required_checks_are_derived(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # The unpatched production path: no producer derives version.provisional_checks yet (STUB(bhn-bdbzh)), so the
    # provisional step fails closed and nothing advances.
    _staged_record(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [
        ("approval.provisional_checks_unknown", "/version")
    ]
    assert _project(lamp_arm) == before


def test_a_call_and_its_request_naming_two_targets_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.specify, request=_approval_request(to="concept")
    )

    _refused_with(result, stage="intent")
    assert (
        result.reason == "the call and its request name two different `to` values, and an approval is for one"
    )
    assert _project(lamp_arm) == before


def test_hand_edited_stage(lamp_arm: Path, intent_flow: LoadedFlow) -> None:
    # the record stands at `layout`, and no decision approves the intent or the variant gate
    before = _project(lamp_arm)
    gates = tuple(_derive(lamp_arm, intent_flow, NoLateFacts()).gates)

    behind = unapproved_edges(intent_flow, gates, Stage.layout)
    found = stage_findings(behind, 12)  # `flow.stage` is on line 12 of product.yaml (FR-041)
    result = transition(_state(lamp_arm, intent_flow), request=_approval_request(version="v1"))

    assert [(f.code, f.subject, f.pointer, f.line) for f in found] == [
        ("flow.stage.unapproved", "intent", "/flow/stage", 12),
        ("flow.stage.unapproved", "variant", "/flow/stage", 12),
    ]
    _refused_with(result, stage="layout")
    assert (
        result.reason
        == "the stage is past gate intent with no decision that approves its edge intent to specify"
    )
    assert result.findings == found
    # The gate's own step is refused from here too, so the next action is the question that names the repair, and
    # each finding's action names the same one.
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _STAGE_REPAIR)
    ]
    assert {f.action for f in found} == {
        "Ask the user: flow.transition refuses every step from this stage. Setting flow.stage back to intent by "
        "hand lets gate intent's step be taken."
    }
    missing = transition(
        _state(lamp_arm, intent_flow), to=Stage.specify, request=_approval_request(version="v1")
    )
    _refused_with(missing, stage="layout")
    assert missing.reason == result.reason
    assert _project(lamp_arm) == before


_STAGE_REPAIR = (
    "Ask the user how to go on: flow.stage in design/product.yaml stands past gate intent, which no decision "
    "approves, so flow.transition refuses every step from this stage, that gate's own step too. Setting "
    "flow.stage back to intent by hand, where the step intent to specify through gate intent leaves from, lets "
    "that step be taken; the engine has no step that repairs the stage yet. Don't take another step, a wrapper or "
    "another tool to get past this gate."
)


# test_validate.py:758 and :771 (an accepted decision approves; a missing or malformed one never does and says why)


def test_an_approved_decision_for_the_edge_approves_the_stage_past_it(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "specify")
    _decide(lamp_arm, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})

    gates = tuple(_derive(lamp_arm, intent_flow, NoLateFacts()).gates)

    assert unapproved_edges(intent_flow, gates, Stage.specify) == ()


@pytest.mark.parametrize("status", ["provisional", "void"])
def test_any_other_status_approves_nothing(lamp_arm: Path, intent_flow: LoadedFlow, status: str) -> None:
    _at(lamp_arm, "specify")
    _decide(lamp_arm, 11, "intent", status, transition={"from": "intent", "to": "specify"})

    result = transition(_state(lamp_arm, intent_flow))

    _refused_with(result, stage="specify")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "intent")]


def test_a_missing_or_malformed_decision_never_approves_and_says_why(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "specify")

    missing = transition(_state(lamp_arm, intent_flow))

    _refused_with(missing, stage="specify")
    assert [(f.code, f.subject) for f in missing.findings] == [("flow.stage.unapproved", "intent")]

    folder = lamp_arm / "design" / "decisions"
    (folder / "DR-011-intent-approved.md").write_text("# not a record\n", encoding="utf-8")
    before = _project(lamp_arm)

    malformed = transition(_state(lamp_arm, intent_flow))

    assert malformed.status is EnvelopeStatus.error
    assert [f.path for f in malformed.findings] == ["design/decisions/DR-011-intent-approved.md"]
    assert _project(lamp_arm) == before


def test_a_void_request_on_a_plain_edge_is_refused_and_the_stage_and_files_stay(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "approved", "transition": {"from": "detail", "to": "bom"}}
    )
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), request=_approval_request(version="v1", decision="void"))

    _refused_with(result, stage="bom")
    assert (
        result.reason
        == "a request with a decision is not taken by this call, so the stage does not move along bom to analysis"
    )
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "analysis"}, False)
    ]
    assert _stage_of(lamp_arm) == "bom"
    assert _project(lamp_arm) == before


def test_a_staged_decision_with_no_transition_does_not_close_its_gate_for_the_order_check(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(lamp_arm, detail={"status": "provisional"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    _refused_with(result, stage="bom")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "detail")]
    assert (
        result.reason == "the stage is past gate detail with no decision that approves its edge detail to bom"
    )
    assert _project(lamp_arm) == before


def test_a_staged_decision_naming_its_own_edge_closes_its_gate_for_the_order_check(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _bom_edge_flow(flow_folder)
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "provisional", "transition": {"from": "detail", "to": "bom"}}
    )

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.analysis)
    assert _stage_of(lamp_arm) == "analysis"


def test_a_record_past_the_assembly_budget_is_an_error_with_one_too_large_finding_and_no_write(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    nest_a_deep_chain(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert result.status is EnvelopeStatus.error
    assert [f.code for f in result.findings] == ["assembly.too_large"]
    assert result.decision_id is None
    assert _project(lamp_arm) == before


def test_a_versionless_plain_edge_on_a_record_past_the_assembly_budget_is_an_error_and_writes_nothing(
    lamp_arm: Path, flow_folder: Path
) -> None:
    plain = _edited_flow(flow_folder, ("guard: record.use_case.present", "guard: record.interfaces.present"))
    _at(lamp_arm, "ground")
    nest_a_deep_chain(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, plain))

    assert result.status is EnvelopeStatus.error
    assert [f.code for f in result.findings] == ["assembly.too_large"]
    assert _stage_of(lamp_arm) == "ground"
    assert _project(lamp_arm) == before


def test_a_gate_on_two_edges_is_closed_by_a_decision_naming_the_edge_the_record_took(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _two_edges_through_detail(flow_folder)
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "provisional", "transition": {"from": "detail", "to": "bom"}}
    )

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    assert result.reason is None
    assert (result.status, result.stage) == (EnvelopeStatus.ok, Stage.analysis)
    assert _stage_of(lamp_arm) == "analysis"


def test_a_gate_on_two_edges_is_not_closed_by_a_decision_naming_neither(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _two_edges_through_detail(flow_folder)
    _approve_gates_before_bom(lamp_arm, detail={"status": "provisional"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    _refused_with(result, stage="bom")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "detail")]
    assert _project(lamp_arm) == before


def test_a_decision_for_an_edge_ahead_of_the_stage_does_not_close_the_gate_behind_it(
    lamp_arm: Path, flow_folder: Path
) -> None:
    flow = _edited_flow(
        flow_folder,
        ("guard: record.bom.reconciled", "guard: record.interfaces.present"),
        (
            "  - {from: detail, to: bom, gate: detail}\n",
            "  - {from: detail, to: bom, gate: detail}\n  - {from: detail, to: design_freeze, gate: detail}\n",
        ),
    )
    _approve_gates_before_bom(
        lamp_arm, detail={"status": "provisional", "transition": {"from": "detail", "to": "design_freeze"}}
    )
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.analysis)

    _refused_with(result, stage="bom")
    assert [(f.code, f.subject) for f in result.findings] == [("flow.stage.unapproved", "detail")]
    assert _project(lamp_arm) == before


def test_a_hand_edit_to_the_last_stage_reports_the_unapproved_gates_not_a_missing_edge(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "release")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow))

    _refused_with(result, stage="release")
    assert (
        result.reason
        == "the stage is past gate intent with no decision that approves its edge intent to specify"
    )
    assert [f.subject for f in result.findings] == [
        "intent",
        "variant",
        "layout_freeze",
        "parts",
        "detail",
        "analysis",
        "design_freeze",
    ]
    assert [(a.tool, a.reason) for a in result.next_actions] == [("flow.guide", _STAGE_REPAIR)]
    assert _project(lamp_arm) == before


def test_an_approval_with_no_version_is_refused_as_evidence_unavailable_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, request=_approval_request())

    assert result.status.value == "refused"
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.evidence_unavailable", "/version")]
    assert result.decision_id is None
    assert _stage_of(lamp_arm) == "intent"
    assert _project(lamp_arm) == before


def test_a_step_the_profile_marks_agent_owned_moves_with_no_approval_and_records_the_profile(
    lamp_arm: Path, hybrid_folder: Path
) -> None:
    # the hybrid profile's intent gate has `asks_user: false`; the lamp-arm record has no selection decision yet
    hybrid = _edited_flow(
        hybrid_folder, ("        - record.selection.decision.present\n", "        - 1 == 1\n")
    )
    (lamp_arm / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _at(lamp_arm, "intent")
    build(lamp_arm)

    result = transition(_state(lamp_arm, hybrid), to=Stage.specify, version="v1")

    assert result.reason is None
    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, "DR-011")
    assert _stage_of(lamp_arm) == "specify"
    front = _decision(lamp_arm, "DR-011")
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == (
        "auto",
        "the flow profile marks the step agent-owned",
    )


def test_no_step_function_takes_more_than_five_arguments() -> None:
    modules = (
        transition_module,
        transition_approval,
        transition_checks,
        transition_edges,
        transition_load,
        transition_state,
    )
    functions = [
        found
        for module in modules
        for found in vars(module).values()
        if inspect.isfunction(found) and found.__module__ == module.__name__
    ]

    assert functions
    assert all(len(inspect.signature(function).parameters) <= 5 for function in functions)
