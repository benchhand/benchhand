# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The key-gates policy (FR-027, FR-032), the recheck window of spec 013's comparison (FR-070, FR-076) and the selection refresh after a committed advance (spec 013, FR-055)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.change_impact_schema import RecheckStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.transition import (
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.selection.refresh import RefreshKind, RefreshPlan, SelectionRefresh
from record.evidence.conftest import build

from .transition_support import (
    _REFRESH_FINDING,
    POLICY_FILE,
    _approval_request,
    _approve,
    _at,
    _bundle,
    _decide,
    _decision,
    _derived_checks,
    _edited_flow,
    _gates,
    _packet,
    _policy,
    _project,
    _provisional_on_v1,
    _published_drawings,
    _Recheck,
    _record,
    _refused_with,
    _shipped,
    _stage_of,
    _staged_record,
    _state,
    _Synthetic,
    _two_edges_through_detail,
    _with_refresh,
    _written,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

# --- the key-gates policy (FR-027, FR-032; bhn-ice) --------------------------------------------------------------
#
# Two policies relax the middle gates. Bare `default: auto` relaxes every gate but the four commitments, `intent`
# and `variant` included (US5 scenario 4). The legacy key-gates policy is `default: auto` with explicit `ask`
# entries for `intent` and `variant`, so under the legacy profile those two still need the user with design
# freeze and release (FR-032, US5 scenario 5). Under the hybrid profile `intent` and `variant` are agent-owned.

DEFAULT_AUTO_POLICY = {"policy_version": 1, "default": "auto", "decision": "DR-010"}


LEGACY_KEY_GATES_POLICY = {
    **DEFAULT_AUTO_POLICY,
    "gates": {"intent": {"mode": "ask"}, "variant": {"mode": "ask"}},
}


FULL_PACKET = ".benchhand/sealed/checks/v1/full/result.json"


def _detail_provisional(root: Path, policy: dict[str, Any] = DEFAULT_AUTO_POLICY) -> None:
    """The lamp-arm record at `bom` under `policy`, bare `default: auto` unless named: every gate before `detail`
    approved, `detail` provisional on v1 (DR-016), and a passing full check on v1."""
    (root / POLICY_FILE).write_text(yaml.safe_dump(policy), encoding="utf-8")
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "brief", "approved", stage="specify", transition={"from": "specify", "to": "concept"})
    _decide(root, 13, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 14, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 15, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(root, 16, "detail", "provisional", transition={"from": "detail", "to": "bom"})
    _at(root, "bom")
    sha = build(root, carried=("full",))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)


def test_under_default_auto_the_hybrid_detail_gate_closes_on_its_passing_full_check_without_the_user(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hybrid = _edited_flow(hybrid_folder)
    _detail_provisional(lamp_arm)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    _published_drawings(monkeypatch)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())
    before = _project(lamp_arm)

    result = transition(state, to=Stage.bom, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-017")
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-017-detail-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-017")
    assert (front.status.value, front.gate, front.version) == ("approved", "detail", "v1")
    assert front.approval is not None and front.approval.channel.value == "auto"
    assert front.relaxation == "DR-010"
    assert front.evidence == [FULL_PACKET]


def test_under_default_auto_the_hybrid_approach_commitment_still_needs_the_user(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hybrid = _edited_flow(hybrid_folder)
    _detail_provisional(lamp_arm)
    (lamp_arm / "design/decisions/DR-014-layout-freeze-approved.md").unlink()
    _decide(lamp_arm, 14, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _derived_checks(monkeypatch, [], sweep_proved=True)
    before = _project(lamp_arm)

    result = transition(replace(_state(lamp_arm, hybrid), facts=_Synthetic()), to=Stage.parts, version="v1")

    _refused_with(result, stage="bom")
    assert [f.code for f in result.findings] == ["decision.approval_missing"]
    assert _project(lamp_arm) == before


# The prototype's detail human step in the shipped legacy flow's auto form, which no shipped rule list blocks yet.
DETAIL_HUMAN = (
    "        - answer.approved\n"
    "        - provisional.id in answer.cites\n"
    "        - >-\n"
    "          full_check.sweep.unproved_intervals.size() == 0\n"
    "          || decisions.items.exists(d, d.id in answer.cites\n"
    "          && d.accepts_unproved_intervals && d.version == version.label)\n"
    "  - id: analysis\n"
)


AUTO_DETAIL = (
    '        - policy.mode == "auto" || (answer.approved && provisional.id in answer.cites)\n'
    "        - full_check.sweep.unproved_intervals.size() == 0\n"
    "  - id: analysis\n"
)


def test_under_the_legacy_key_gates_policy_the_detail_gate_closes_on_its_passing_full_check_without_the_user(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = _edited_flow(flow_folder, (DETAIL_HUMAN, AUTO_DETAIL))
    _detail_provisional(lamp_arm, LEGACY_KEY_GATES_POLICY)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    _published_drawings(monkeypatch)
    before = _project(lamp_arm)

    result = transition(replace(_state(lamp_arm, legacy), facts=_Synthetic()), to=Stage.bom, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-017")
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-017-detail-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-017")
    assert front.approval is not None and front.approval.channel.value == "auto"
    assert (front.relaxation, front.evidence) == ("DR-010", [FULL_PACKET])


@pytest.mark.parametrize(
    ("gate", "stage", "to"),
    [("intent", "intent", Stage.specify), ("variant", "concept", Stage.layout)],
)
def test_under_the_legacy_key_gates_policy_intent_and_variant_still_need_the_user(
    lamp_arm: Path, intent_flow: LoadedFlow, gate: str, stage: str, to: Stage
) -> None:
    (lamp_arm / POLICY_FILE).write_text(yaml.safe_dump(LEGACY_KEY_GATES_POLICY), encoding="utf-8")
    if gate == "variant":
        _decide(lamp_arm, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _at(lamp_arm, stage)
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=to, version="v1")

    assert _policy(lamp_arm, intent_flow).needs_approval(gate)
    _refused_with(result, stage=stage)
    assert [f.code for f in result.findings] == ["decision.approval_missing"]
    assert _project(lamp_arm) == before


@pytest.mark.parametrize("name", ["flow.yaml", "hybrid.yaml", "hybrid-2.yaml"])
def test_the_variant_gate_of_every_shipped_profile_is_the_concept_stages_gate_on_the_concept_to_layout_edge(
    name: str,
) -> None:
    flow = _shipped(name).flow

    gates = {gate.id: gate.stage for gate in flow.gates}
    edges = [(edge.from_, edge.to) for edge in flow.edges if edge.gate == "variant"]

    assert gates["variant"] is Stage.concept
    assert edges == [(Stage.concept, Stage.layout)]


@pytest.mark.parametrize("step", ["provisional", "human"])
def test_a_gate_step_over_an_incomplete_recheck_window_is_refused_even_when_the_selection_is_current(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full") if step == "human" else ("validate",))
    request = None
    if step == "human":
        _provisional_on_v1(lamp_arm)
        _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
        request = _approval_request()
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    state = replace(_state(lamp_arm, intent_flow), facts=_Recheck(RecheckStatus.incomplete))
    before = _project(lamp_arm)

    result = transition(state, to=Stage.parts, version="v1", request=request)

    _refused_with(result, stage="layout" if step == "provisional" else "parts")
    assert [(f.code, f.subject) for f in result.findings] == [
        ("flow.transition.recheck_incomplete", "layout_freeze")
    ]
    assert _project(lamp_arm) == before


def test_a_complete_recheck_window_refuses_no_gate_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    state = replace(_state(lamp_arm, intent_flow), facts=_Recheck(RecheckStatus.complete))

    result = transition(state, to=Stage.parts, version="v1")

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-013", Stage.parts)


def test_an_advance_whose_refresh_returns_findings_carries_them_in_its_result(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    calls: list[str] = []

    def refresh() -> RefreshPlan:
        calls.append(_stage_of(lamp_arm))  # it runs after the stage moved
        return RefreshPlan(RefreshKind.REOPENED, findings=(_REFRESH_FINDING,))

    state = _with_refresh(_state(lamp_arm, intent_flow), refresh)

    result = _approve(state, to=Stage.specify, version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-011", Stage.specify)
    assert result.findings == (_REFRESH_FINDING,)
    assert result.refresh == "reopened"
    assert calls == ["specify"]


def test_a_refresh_that_raises_after_the_commit_gives_the_committed_result_and_an_error_finding(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)

    def refresh() -> RefreshPlan:
        raise OSError("the disk went away")

    state = _with_refresh(_state(lamp_arm, intent_flow), refresh)

    result = _approve(state, to=Stage.specify, version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-011", Stage.specify)
    assert [(f.code, f.severity.value) for f in result.findings] == [
        ("flow.transition.refresh_failed", "error")
    ]
    assert "disk" not in result.findings[0].message
    assert result.refresh is None
    assert _stage_of(lamp_arm) == "specify"  # the commit stands
    assert _decision(lamp_arm, "DR-011").status.value == "approved"


def test_the_selection_refresh_of_the_project_runs_after_the_advance(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    state = _with_refresh(
        _state(lamp_arm, intent_flow), SelectionRefresh(lamp_arm, lambda: date(2026, 12, 11)).refresh
    )

    result = _approve(state, to=Stage.specify, version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.stage) == (EnvelopeStatus.ok, "DR-011", Stage.specify)
    assert (result.refresh, result.findings) == ("absent", ())


def test_no_refresh_runs_for_a_refused_call_or_a_step_that_moves_no_stage(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    calls: list[str] = []

    def refresh() -> RefreshPlan:
        calls.append("run")
        return RefreshPlan(RefreshKind.ABSENT)

    state = _with_refresh(_state(lamp_arm, intent_flow), refresh)

    refused = transition(state, to=Stage.specify, version="v1")

    _refused_with(refused, stage="intent")
    assert (calls, refused.refresh, refused.findings[0].code) == ([], None, "decision.approval_missing")


def test_an_alternate_edge_that_would_skip_an_open_gate_is_refused(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # parts to bom goes through gate detail; the parts gate, on parts to detail, is still open.
    flow = _two_edges_through_detail(flow_folder)
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _at(lamp_arm, "parts")
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.bom, version="v1")

    _refused_with(result, stage="parts")
    assert result.reason == (
        "the step parts to bom through gate detail would leave the stage past gate parts, "
        "with no decision that approves its edge parts to detail"
    )
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "detail", "version": "v1"}, False)
    ]
    assert _project(lamp_arm) == before


def test_a_provisional_recorded_for_another_edge_of_the_gate_is_never_reused_for_this_one(
    lamp_arm: Path, flow_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # detail's provisional on v1 names detail to bom; the call takes the alternate parts to bom through detail.
    flow = _two_edges_through_detail(flow_folder)
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 14, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(lamp_arm, 15, "detail", "provisional", transition={"from": "detail", "to": "bom"})
    _at(lamp_arm, "parts")
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, flow), to=Stage.bom, version="v1")

    _refused_with(result, stage="parts")
    assert (
        result.reason
        == "the decision the step resolves to is not gate detail's on parts to bom through gate detail"
    )
    assert _project(lamp_arm) == before


def test_an_earlier_human_step_still_resolves_after_a_later_advance_and_writes_only_its_decision(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1 has advanced layout to parts (layout_freeze, DR-013) and parts to detail (parts, DR-014).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _decide(lamp_arm, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _at(lamp_arm, "detail")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-015")
    assert result.stage is Stage.detail
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-015-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-015")
    assert front.transition is not None
    assert (front.gate, front.transition.from_.value, front.transition.to.value) == (
        "layout_freeze",
        "layout",
        "parts",
    )


def test_a_failed_full_packet_voids_the_recorded_gate_before_its_human_step(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].state == "void"
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    # The pending VOID reopens layout: the stage reads as layout, and the refused call writes nothing. The
    # reopened gate's first step on v1 is refused for good, as v1's full check failed, so no step is named.
    _refused_with(result, stage="layout")
    assert result.findings == ()
    assert [(a.tool, a.arguments) for a in result.next_actions] == [("flow.guide", None)]
    assert _project(lamp_arm) == before
