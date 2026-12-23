# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provisional step and the human step that follows it (spec 001, FR-008 to FR-018), through `transition` on a copy of the lamp-arm record."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow import transition as transition_module
from benchhand_core.flow.transition import (
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from record.evidence.conftest import build

from .transition_support import (
    PRODUCT,
    _approval_request,
    _bundle,
    _decide,
    _decision,
    _decisions_of,
    _derived_checks,
    _gates,
    _MajorReview,
    _packet,
    _project,
    _provisional_on_v1,
    _record,
    _refused_with,
    _stage_of,
    _staged_record,
    _state,
    _written,
)
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

STAGED_SOURCE = "the engine's provisional step: every fast check it requires passed and is current"


PROVISIONAL_FILE = "design/decisions/DR-013-layout-freeze-provisional-on-v1.md"


FULL_PENDING = "the human step of gate layout_freeze opens only after the full check passes on v1"


def test_a_provisional_step_with_passing_current_fast_checks_records_one_auto_decision_and_advances_the_edge(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (result.status, result.reason, result.decision_id) == (EnvelopeStatus.ok, None, "DR-013")
    assert result.stage is Stage.parts
    assert _stage_of(lamp_arm) == "parts"
    assert sorted(_written(before, lamp_arm)) == [PROVISIONAL_FILE, "design/decisions/index.md", PRODUCT]
    front = _decision(lamp_arm, "DR-013")
    assert (front.status.value, front.gate, front.stage.value, front.version) == (
        "provisional",
        "layout_freeze",
        "layout",
        "v1",
    )
    assert front.approval is not None
    assert (front.approval.channel.value, front.approval.by) == ("auto", STAGED_SOURCE)
    assert front.transition is not None
    assert (front.transition.from_.value, front.transition.to.value) == ("layout", "parts")
    assert front.evidence == [".benchhand/sealed/checks/v1/validate/result.json"]
    gate = _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"]
    assert (gate.state, gate.version, gate.decision) == ("provisional", "v1", "DR-013")


@pytest.mark.parametrize(("fast", "stale"), [("fail", ()), ("pass", ("validate",))], ids=["failed", "stale"])
def test_a_failed_or_stale_fast_check_refuses_the_provisional_step(
    lamp_arm: Path,
    intent_flow: LoadedFlow,
    monkeypatch: pytest.MonkeyPatch,
    fast: str,
    stale: tuple[str, ...],
) -> None:
    _staged_record(lamp_arm, fast)
    _derived_checks(monkeypatch, ["validate"], stale)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.provisional_check", "/version")]
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("checks.run", {"version": "v1", "check": "validate"}, False)
    ]
    assert _project(lamp_arm) == before


def test_asking_twice_for_the_provisional_step_of_one_gate_and_version_changes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    first = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")
    assert (first.status, first.decision_id) == (EnvelopeStatus.ok, "DR-013")
    after_first = _project(lamp_arm)

    again = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (again.status, again.reason, again.decision_id) == (EnvelopeStatus.ok, None, "DR-013")
    assert again.stage is Stage.parts
    assert _project(lamp_arm) == after_first
    assert [name for name in _decisions_of(lamp_arm) if "layout-freeze" in name] == [
        "DR-013-layout-freeze-provisional-on-v1.md"
    ]


def test_a_repeated_provisional_step_from_its_own_stage_moves_the_stage_and_records_no_second_decision(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stage is back at layout, as a hand edit leaves it, with the provisional decision on v1 recorded.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    assert (result.status, result.stage, result.decision_id) == (EnvelopeStatus.ok, Stage.parts, "DR-013")
    assert set(_written(before, lamp_arm)) == {PRODUCT}
    assert [name for name in _decisions_of(lamp_arm) if "layout-freeze" in name] == [
        "DR-013-layout-freeze-provisional.md"
    ]


def test_a_replay_whose_provisional_decision_a_pending_void_withdrew_is_refused_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As the repeat above, with a MAJOR light-review finding on v1: the gate reads void, a VOID no one wrote yet.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _derived_checks(monkeypatch, ["validate"])
    assert _gates(lamp_arm, intent_flow, _MajorReview(), "v1")["layout_freeze"].state == "void"
    before = _project(lamp_arm)

    result = transition(
        replace(_state(lamp_arm, intent_flow), facts=_MajorReview()), to=Stage.parts, version="v1"
    )

    _refused_with(result, stage="layout")
    # The call is judged on the record the pending VOID leaves, where the engine's VOID withdraws DR-013, so the
    # replay is refused. The refused call writes nothing, that VOID included, so the reason cites no id for it.
    assert [f.code for f in result.findings] == ["approval.provisional_voided"]
    assert result.reason == (
        "gate layout_freeze: a pending VOID withdraws the provisional decision DR-013 of this gate and version; "
        "no record of that VOID was written"
    )
    assert _project(lamp_arm) == before


def test_a_replay_whose_provisional_decision_a_later_approval_supersedes_is_refused_and_the_stage_stays(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As the repeat above, with DR-014 approving the same edge on v1 and superseding DR-013 by name.
    _staged_record(lamp_arm)
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _decide(
        lamp_arm,
        14,
        "layout_freeze",
        "approved",
        transition={"from": "layout", "to": "parts"},
        supersedes=["DR-013"],
    )
    _derived_checks(monkeypatch, ["validate"])
    assert _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"].decision == "DR-014"
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert result.reason == (
        "a later decision of gate layout_freeze supersedes its provisional decision DR-013, so the stage stays"
    )
    assert _project(lamp_arm) == before


def test_a_provisional_step_on_a_version_whose_snapshot_was_edited_is_refused_as_evidence_unavailable(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The gates behind layout are approved on v2, which isn't built, so only v1's folder is read; a byte of its
    # sealed snapshot is then flipped, so no digest forms and its prerequisites aren't derived either.
    _decide(lamp_arm, 11, "intent", "approved", version="v2", transition={"from": "intent", "to": "specify"})
    _decide(
        lamp_arm,
        12,
        "variant",
        "approved",
        version="v2",
        stage="concept",
        transition={"from": "concept", "to": "layout"},
    )
    sha = build(lamp_arm, carried=("validate",))
    _bundle(lamp_arm, "v1", "validate", _packet(_record(lamp_arm), "pass"), sha, check="validate")
    snapshot = lamp_arm / ".benchhand/sealed/versions/v1/record/requirements.yaml"
    data = snapshot.read_bytes()
    snapshot.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [("approval.evidence_unavailable", "/version")]
    assert _project(lamp_arm) == before


def test_a_provisional_step_carrying_an_approval_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [
        ("approval.provisional_approval_given", "/approval")
    ]
    assert _project(lamp_arm) == before


def test_a_provisional_step_that_names_no_version_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _staged_record(lamp_arm)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts)

    _refused_with(result, stage="layout")
    assert [(f.code, f.pointer) for f in result.findings] == [
        ("approval.provisional_version_missing", "/version")
    ]
    assert _project(lamp_arm) == before


def test_a_provisional_step_on_a_version_whose_full_check_failed_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1's provisional decision is recorded and the stage is back at layout; v1's full check then failed.
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    _derived_checks(monkeypatch, ["validate"])
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v1")

    _refused_with(result, stage="layout")
    assert (
        result.reason
        == "the full check of v1 failed, so gate layout_freeze can't pass on it; only a new version can"
    )
    assert _project(lamp_arm) == before


def test_a_full_check_on_another_version_does_not_open_the_human_step(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)
    _provisional_on_v1(lamp_arm)
    v2 = build(lamp_arm, "v2", carried=("full",))
    _bundle(lamp_arm, "v2", "full", _packet(_record(lamp_arm), "pass"), v2)
    before = _project(lamp_arm)
    state = _state(lamp_arm, intent_flow)

    on_v1 = transition(state, to=Stage.parts, version="v1", request=_approval_request())
    on_v2 = transition(state, to=Stage.parts, version="v2", request=_approval_request())

    _refused_with(on_v1, stage="parts")
    assert on_v1.reason == FULL_PENDING
    _refused_with(on_v2, stage="parts")
    assert on_v2.reason == "the human step of gate layout_freeze decides on its provisional version v1"
    # The human step on v1 is refused too, as on_v1 shows, so the next action is its prerequisite: the full check.
    assert [(a.tool, a.arguments, a.needs_user) for a in on_v2.next_actions] == [
        ("checks.run", {"version": "v1", "check": "full"}, False)
    ]
    assert _project(lamp_arm) == before


def test_a_human_step_on_another_version_binds_its_replacement_to_the_provisional_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)
    _provisional_on_v1(lamp_arm)
    v2 = build(lamp_arm, "v2")
    _bundle(lamp_arm, "v2", "full", _packet(_record(lamp_arm), "pass"), v2)

    # The unvetted refusal, as the engine gives it before the preflight judges its next action.
    state = _state(lamp_arm, intent_flow)
    on_v2 = transition_module._bare_preflight(state)(Stage.parts, "v2", _approval_request())

    assert on_v2 is not None
    assert [a.arguments for a in on_v2.next_actions] == [{"to": "parts", "version": "v1"}]
    assert on_v2.bindings == ("v1",)


def test_the_human_step_is_refused_before_the_full_check_passes(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _staged_record(lamp_arm)
    _provisional_on_v1(lamp_arm)
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    _refused_with(result, stage="parts")
    assert result.reason == FULL_PENDING
    assert [(a.tool, a.arguments, a.needs_user) for a in result.next_actions] == [
        ("checks.run", {"version": "v1", "check": "full"}, False)
    ]
    assert _project(lamp_arm) == before
