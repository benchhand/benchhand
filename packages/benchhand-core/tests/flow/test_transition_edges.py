# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition core on plain edges and human approvals (spec 001, FR-008 to FR-018): each case runs `transition` on a copy of the lamp-arm record, through the write boundary and the flow writer, and reads the project back."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import TransitionApproval, TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.transition import (
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from record.evidence.conftest import build

from .transition_support import (
    POLICY_FILE,
    PRODUCT,
    _approval_request,
    _approve,
    _at,
    _decision,
    _edited_flow,
    _gates,
    _project,
    _refused_with,
    _stage_of,
    _state,
    _written,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

# The digest of the gate view of the intent gate on v1, intent to specify, before v1 is built and before any
# approval: every item the record holds listed as added, and no evidence digest.
# The gate view of gate intent on v1 as `build` builds it.
INTENT_VIEW = "1ba065db8063813ea33d1dcffc40c948b010d2a131b03eb0f24ce03a9fe64dfa"


def test_a_plain_edge_moves_at_once_and_writes_no_decision(lamp_arm: Path, flow_folder: Path) -> None:
    # the guard reads the record's interfaces, which the record has
    plain = _edited_flow(flow_folder, ("guard: record.use_case.present", "guard: record.interfaces.present"))
    _at(lamp_arm, "ground")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, plain))

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, None)
    assert result.stage is Stage.intent
    assert set(_written(before, lamp_arm)) == {PRODUCT}
    assert _stage_of(lamp_arm) == "intent"
    kept = yaml.safe_load(before[PRODUCT])
    now = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))
    assert now == {**kept, "flow": {**kept["flow"], "stage": "intent"}}


def test_a_skipped_gate_is_refused_naming_the_missing_step_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.concept, version="v1")

    _refused_with(result, stage="intent")
    assert (
        result.reason
        == "no edge leaves intent for concept; the next step is intent to specify through gate intent"
    )
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "specify", "version": "v1"}, True)
    ]
    assert _project(lamp_arm) == before


def test_a_refusal_names_no_step_the_transition_refuses_even_with_the_users_approval(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # No version is built, so the human step of gate intent is refused after the user's approval too: no built
    # version forms the evidence digest it records (FR-068). The refusal names that step neither without a version
    # nor on v1, only the guide.
    _at(lamp_arm, "intent")

    skipped = transition(_state(lamp_arm, intent_flow), to=Stage.concept)
    unapproved = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    for result in (skipped, unapproved):
        _refused_with(result, stage="intent")
        assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
            ("flow.guide", None, False)
        ]


def test_a_human_gate_without_an_approval_is_refused_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    _refused_with(result, stage="intent")
    assert (
        result.reason
        == "gate intent: the gate's human step needs the user's approval, and the request carries none"
    )
    assert [(f.code, f.pointer) for f in result.findings] == [("decision.approval_missing", "/approval")]
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "specify", "version": "v1", "listing_sha256": INTENT_VIEW}, True)
    ]
    assert result.gate_view is not None and result.gate_view.listing_sha256 == INTENT_VIEW
    assert result.gate_view.items and {i.status.value for i in result.gate_view.items} == {"added"}
    assert _project(lamp_arm) == before


def test_under_a_cited_auto_mode_a_middle_single_human_gate_closes_with_an_auto_decision(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    policy = {"policy_version": 1, "gates": {"intent": {"mode": "auto", "decision": "DR-010"}}}
    (lamp_arm / POLICY_FILE).write_text(yaml.safe_dump(policy), encoding="utf-8")
    sha = build(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-011")
    assert result.stage is Stage.specify
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-011-intent-approved-on-v1.md",
        "design/decisions/index.md",
        PRODUCT,
    ]
    front = _decision(lamp_arm, "DR-011")
    assert (front.status.value, front.gate, front.version, front.relaxation) == (
        "approved",
        "intent",
        "v1",
        "DR-010",
    )
    assert front.approval is not None
    assert front.approval.channel.value == "auto"
    assert front.transition is not None
    assert (front.transition.from_.value, front.transition.to.value) == ("intent", "specify")
    assert front.evidence_sha256 is not None and len(front.evidence_sha256) == 64
    assert sha  # the version the digest was formed from was built


def _blank_approval() -> TransitionRequest:
    """A blank quote, which the contract refuses to build, as a caller that bypassed validation could send it."""
    approval = TransitionApproval.model_construct(channel="chat", by="the owner", quote="   ")
    return TransitionRequest.model_construct(approval=approval)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ("empty", "decision.approval_missing"),
        ("blank", "decision.request_blank"),
        ("declined", None),
    ],
)
def test_an_empty_blank_or_declined_answer_records_nothing_and_leaves_the_gate_open(
    lamp_arm: Path, intent_flow: LoadedFlow, answer: str, code: str | None
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    requests = {
        "empty": TransitionRequest(version="v1"),
        "blank": _blank_approval(),
        "declined": _approval_request(version="v1", decision="void"),
    }
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.specify, version="v1", request=requests[answer]
    )

    _refused_with(result, stage="intent")
    assert [f.code for f in result.findings] == ([code] if code else [])
    assert _project(lamp_arm) == before
    assert _gates(lamp_arm, intent_flow)["intent"].state == "open"


def test_a_valid_approval_passes_the_gate_and_writes_one_decision_naming_its_gate_and_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-011")
    assert result.stage is Stage.specify
    assert _stage_of(lamp_arm) == "specify"
    added = [path for path in _written(before, lamp_arm) if path.startswith("design/decisions/DR-")]
    assert added == ["design/decisions/DR-011-intent-approved-on-v1.md"]
    front = _decision(lamp_arm, "DR-011")
    assert (front.status.value, front.gate, front.stage.value, front.version) == (
        "approved",
        "intent",
        "intent",
        "v1",
    )
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by, front.approval.quote) == (
        "chat",
        "the owner",
        "Yes, approve the intent.",
    )
    assert _gates(lamp_arm, intent_flow)["intent"].approved


def test_an_undeclared_target_is_refused_naming_the_next_valid_call(
    lamp_arm: Path, intent_flow: LoadedFlow, flow_folder: Path
) -> None:
    # the guard reads the record's interfaces, which the record has
    plain = _edited_flow(flow_folder, ("guard: record.use_case.present", "guard: record.interfaces.present"))
    _at(lamp_arm, "ground")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, plain), to=Stage.release)
    unguarded = transition(_state(lamp_arm, intent_flow), to=Stage.release)

    _refused_with(result, stage="ground")
    assert result.reason == "no edge leaves ground for release; the next step is ground to intent"
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("flow.transition", {"to": "intent"}, False)
    ]
    # Under the flow whose guard `record.use_case.present` reads false, the transition refuses that step too, so
    # the refusal names it in its reason but not as a call.
    _refused_with(unguarded, stage="ground")
    assert unguarded.reason == result.reason
    assert [(a.tool, a.arguments) for a in unguarded.next_actions] == [("flow.guide", None)]
    assert _project(lamp_arm) == before


def test_a_requirement_of_the_human_step_that_fails_refuses_even_a_valid_approval(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    _at(lamp_arm, "intent")
    build(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, flow), version="v1", request=_approval_request())

    _refused_with(result, stage="intent")
    assert result.reason == "the human step of gate intent doesn't hold: /gates/0/requires/human/0"
    assert _project(lamp_arm) == before


def test_a_plain_edge_whose_guard_fails_is_refused(lamp_arm: Path, intent_flow: LoadedFlow) -> None:
    _at(lamp_arm, "ground")  # the guard `record.use_case.present` reads false: the use case is unknown
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow))

    _refused_with(result, stage="ground")
    assert result.reason == "the guard of the edge ground to intent doesn't hold"
    assert _project(lamp_arm) == before
