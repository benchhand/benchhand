# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The human step over unproved intervals, its decision, and the agent-owned human step, through `transition` on a copy of the lamp-arm record."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import (
    SweepFacts,
)
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow import (
    transition_load,
)
from benchhand_core.flow.activation import (
    SealedVersion,
    gate_activation,
)
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.transition import (
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.model import Record
from record.evidence.conftest import build

from .transition_support import (
    INTENT_HUMAN,
    OPEN_INTENT,
    POLICY_FILE,
    _accept_intervals,
    _approval_request,
    _approve,
    _approved_on,
    _at,
    _bundle,
    _decide,
    _decision,
    _derive,
    _derived_checks,
    _edited_flow,
    _gates,
    _packet,
    _project,
    _provisional_on_v1,
    _record,
    _refused_with,
    _staged_record,
    _state,
    _Synthetic,
    _written,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

UNPROVED = (
    "the human step of gate layout_freeze needs a full sweep on v1 with no interval unproved, "
    "or a decision on that version that accepts them"
)


# The prototype's layout_freeze sweep requirement, and one that reads the field but never fails.
SHIPPED_SWEEP = (
    "          full_check.sweep.unproved_intervals.size() == 0\n"
    "          || decisions.items.exists(d, d.id in answer.cites\n"
    "          && d.accepts_unproved_intervals && d.version == version.label)\n"
)


LAX_SWEEP = "          full_check.sweep.unproved_intervals.size() >= 0\n"


def test_the_human_step_is_refused_while_unproved_intervals_remain_and_its_first_call_offers_no_view(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # No producer assesses the sweep yet, so one unproved interval stands in for it (STUB(bhn-mol-g7o.20)), and no
    # decision accepts it (STUB(bhn-bdbzh)).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].state == "full_passed"
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.unproved_intervals", "/version")]
    assert result.gate_view is None
    assert _project(lamp_arm) == before


def test_a_sweep_requirement_that_never_fails_still_leaves_the_human_step_refused_on_unproved_intervals(
    lamp_arm: Path, flow_folder: Path
) -> None:
    # The loader accepts the requirement, since it reads the field (FR-016); the transition refuses on the facts.
    flow = _edited_flow(flow_folder, (INTENT_HUMAN, OPEN_INTENT), (SHIPPED_SWEEP, LAX_SWEEP))
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, flow), to=Stage.parts, version="v1", request=_approval_request())

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert [f.code for f in result.findings] == ["approval.unproved_intervals"]
    assert _project(lamp_arm) == before


INTERVAL = "lid/base:10-20"  # an interval the assessed full sweep of v1 leaves unproved


def _left_unproved(monkeypatch: pytest.MonkeyPatch, *intervals: str) -> None:
    """Give each version's full check an assessed sweep that leaves `intervals` unproved, on top of what
    `_derived_checks` derived; no producer assesses the sweep yet (STUB(bhn-mol-g7o.20))."""
    read = transition_load.read_sealed_version

    def assessed(
        root: Path, record: Record, label: str, *, legacy_record: bool = False
    ) -> SealedVersion | None:
        sealed = read(root, record, label, legacy_record=legacy_record)
        if sealed is None or sealed.full_check is None:
            return sealed
        sweep = SweepFacts(unproved_intervals=list(intervals))
        return replace(sealed, full_check=sealed.full_check.model_copy(update={"sweep": sweep}))

    monkeypatch.setattr(transition_load, "read_sealed_version", assessed)


def test_the_human_step_passes_when_a_decision_on_its_version_accepts_the_unproved_intervals_and_cites_it(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The prototype's requirement reads the acceptance through answer.cites, which the engine fills (FR-011).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _accept_intervals(lamp_arm, 14, "v1")
    _derived_checks(monkeypatch, ["validate"])
    _left_unproved(monkeypatch, INTERVAL)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-015")
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-015-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-015")
    assert (front.status.value, front.version, front.accepts_intervals) == ("approved", "v1", "DR-014")
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].approved

    # A normal update rejects the acceptance DR-015 cites: the approval keeps its file, but the replay no longer
    # counts it, so the gate reads its provisional step again, the next gate's prerequisite reads it unapproved,
    # and a repeat of the human step is the human step again, refused (FR-011, FR-051).
    rejected = update_decision(
        WriteBoundary(lamp_arm, RecordStoreDecisionWriter()), DecisionUpdate("DR-014", status="rejected")
    )
    assert rejected.findings == ()
    assert _decision(lamp_arm, "DR-015").accepts_intervals == "DR-014"
    context = _derive(lamp_arm, intent_flow, NoLateFacts(), "v1")
    gate = {gate.id: gate for gate in context.gates}["layout_freeze"]
    assert (gate.approved, gate.decision) == (False, "DR-013")
    assert not _approved_on(context, "layout_freeze", ("layout", "parts"))
    previous = gate_activation(context, "parts", edge=("parts", "detail")).prev_human_gate
    assert previous is not None and (previous.id, previous.approved) == ("layout_freeze", False)
    repeat = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )
    _refused_with(repeat, stage="parts")
    assert repeat.reason == UNPROVED

    # A new accepted decision on v1 replaces the rejected one: the human step is offered again and its approval
    # cites the replacement, though the historical DR-015 is still on disk (FR-011, FR-051).
    _accept_intervals(lamp_arm, 16, "v1")
    offered = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")
    assert [
        (a.tool, (a.arguments or {}).get("to"), (a.arguments or {}).get("version"))
        for a in offered.next_actions
    ] == [("flow.transition", "parts", "v1")]
    retry = _approve(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request())
    assert (retry.status, retry.reason, retry.decision_id) == (EnvelopeStatus.ok, None, "DR-017")
    replacement = _decision(lamp_arm, "DR-017")
    assert (replacement.status.value, replacement.version, replacement.accepts_intervals) == (
        "approved",
        "v1",
        "DR-016",
    )
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].approved


@pytest.mark.parametrize(
    ("version", "status"),
    [pytest.param("v2", "accepted", id="another-version"), pytest.param("v1", "proposed", id="not-accepted")],
)
def test_the_human_step_is_refused_when_the_only_acceptance_of_the_unproved_intervals_is_on_another_version(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, version: str, status: str
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _accept_intervals(lamp_arm, 14, version, status)
    _derived_checks(monkeypatch, ["validate"])
    _left_unproved(monkeypatch, INTERVAL)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.unproved_intervals", "/version")]
    assert result.gate_view is None
    assert _project(lamp_arm) == before


def test_an_acceptance_on_the_version_never_stands_in_for_a_sweep_that_was_not_assessed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    # No producer assesses the sweep yet (STUB(bhn-mol-g7o.20)): an acceptance accepts intervals, not a missing sweep.
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _accept_intervals(lamp_arm, 14, "v1")
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == UNPROVED
    assert _project(lamp_arm) == before


def test_a_version_that_failed_a_check_for_good_takes_no_human_step_once_its_rerun_passed(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1's validate check failed, then its rerun passed: the fast and full checks read pass, and the permanent
    # VersionFacts.failed keeps the failure (FR-072).
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True, failed=("validate",))
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == (
        "v1 failed validate for good, so gate layout_freeze can't pass on it; only a new version can"
    )
    assert _project(lamp_arm) == before


def test_the_human_step_on_the_recorded_edge_writes_its_decision_and_leaves_the_stage(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _provisional_on_v1(lamp_arm)
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-014")
    assert result.stage is Stage.parts
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-014-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-014")
    assert (front.status.value, front.gate, front.stage.value, front.version) == (
        "approved",
        "layout_freeze",
        "layout",
        "v1",
    )
    assert front.approval is not None and front.approval.channel.value == "chat"
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].approved


@pytest.mark.parametrize("step", ["human", "provisional", "staged_human"])
def test_decision_names_transition(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Each gate decision the service writes names the edge it approves, in its `from` and `to`."""
    expected = {
        "human": ("DR-011", {"from": "intent", "to": "specify"}),
        "provisional": ("DR-013", {"from": "layout", "to": "parts"}),
        "staged_human": ("DR-014", {"from": "layout", "to": "parts"}),
    }[step]
    if step == "human":
        _at(lamp_arm, "intent")
        build(lamp_arm)
        result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())
    else:
        sha = _staged_record(
            lamp_arm, carried=("validate", "full") if step == "staged_human" else ("validate",)
        )
        _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
        if step == "staged_human":
            _provisional_on_v1(lamp_arm)
            _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
            result = _approve(
                _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
            )
        else:
            result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (result.status, result.decision_id) == (EnvelopeStatus.ok, expected[0])
    front = _decision(lamp_arm, expected[0])
    assert front.transition is not None
    assert front.transition.model_dump(by_alias=True, mode="json") == expected[1]


def _agent_owned_parts(root: Path) -> None:
    """The lamp-arm record at `detail` under the hybrid profile: the gates before `parts` approved, the agent-owned
    `parts` gate provisional on v1 (DR-015) for its edge, and a passing full check on v1."""
    (root / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _decide(root, 11, "intent", "approved", transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "brief", "approved", stage="specify", transition={"from": "specify", "to": "concept"})
    _decide(root, 13, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 14, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 15, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _at(root, "detail")
    sha = build(root, carried=("full",))
    _bundle(root, "v1", "full", _packet(_record(root), "pass"), sha)


def test_an_agent_owned_staged_human_step_without_an_approval_records_one_auto_decision_and_a_retry_changes_nothing(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The hybrid profile's parts gate is agent-owned and full_passed on v1, so its human step is the one due.
    hybrid = _edited_flow(hybrid_folder)
    _agent_owned_parts(lamp_arm)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())
    assert _gates(lamp_arm, hybrid, _Synthetic(), "v1")["parts"].state == "full_passed"
    before = _project(lamp_arm)

    result = transition(state, to=Stage.detail, version="v1")
    after_first = _project(lamp_arm)
    again = transition(state, to=Stage.detail, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-016")
    assert result.stage is Stage.detail
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-016-parts-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-016")
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == (
        "auto",
        "the flow profile marks the step agent-owned",
    )
    assert (again.status, again.reason, again.decision_id, again.stage) == (
        EnvelopeStatus.ok,
        None,
        "DR-016",
        Stage.detail,
    )
    assert _project(lamp_arm) == after_first


def test_a_targetless_agent_owned_human_step_at_a_stage_no_edge_leaves_is_retried_with_no_change(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With the detail to bom edge gone, parts to detail is the call's only step: the first call without `to` takes
    # the human step, and the same call again finds the approval it wrote. layout_freeze's approval is on v2, so the
    # parts gate's is the one approved staged step on v1.
    hybrid = _edited_flow(hybrid_folder, ("  - {from: detail, to: bom, gate: detail}\n", ""))
    _agent_owned_parts(lamp_arm)
    _decide(
        lamp_arm, 14, "layout_freeze", "approved", version="v2", transition={"from": "layout", "to": "parts"}
    )
    _derived_checks(monkeypatch, [], sweep_proved=True)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())

    first = transition(state, version="v1")
    after_first = _project(lamp_arm)
    again = transition(state, version="v1")

    assert (first.status, first.reason, first.decision_id) == (EnvelopeStatus.ok, None, "DR-016")
    assert (again.status, again.reason, again.decision_id, again.stage) == (
        EnvelopeStatus.ok,
        None,
        "DR-016",
        Stage.detail,
    )
    assert _project(lamp_arm) == after_first


def test_an_agent_owned_staged_human_step_with_an_approval_records_an_auto_decision(
    lamp_arm: Path, hybrid_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hybrid = _edited_flow(hybrid_folder)
    _agent_owned_parts(lamp_arm)
    _derived_checks(monkeypatch, [], sweep_proved=True)
    state = replace(_state(lamp_arm, hybrid), facts=_Synthetic())
    before = _project(lamp_arm)

    result = transition(state, to=Stage.detail, version="v1", request=_approval_request())

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-016")
    assert result.stage is Stage.detail
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-016-parts-approved-on-v1.md",
        "design/decisions/index.md",
    ]
    front = _decision(lamp_arm, "DR-016")
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == (
        "auto",
        "the flow profile marks the step agent-owned",
    )
    assert front.transition is not None
    assert (front.transition.from_.value, front.transition.to.value) == ("parts", "detail")
