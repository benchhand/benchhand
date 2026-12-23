# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The VOID cascade: a pending void recorded before the next step, a user void and the held gates (FR-017, research R10)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import (
    LightReviewFacts,
    LightReviewFinding,
    LightReviewFindings,
)
from benchhand_contracts.models.flow.flow_schema import TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow import (
    transition_checks,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.transition import (
    FlowResult,
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.errors import RecordReadError
from record.evidence.conftest import build

from .transition_support import (
    EVIDENCE,
    PRODUCT,
    _approval_request,
    _approve,
    _at,
    _bundle,
    _decide,
    _decision,
    _decisions_of,
    _derived_checks,
    _gates,
    _packet,
    _project,
    _record,
    _refused_with,
    _stage_of,
    _staged_record,
    _state,
    _with_edge,
    _written,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

# --- the VOID cascade (FR-017, research R10; bhn-bq8) -----------------------------------------------------------


def _first_action(result: FlowResult) -> tuple[str, dict[str, Any] | None, bool]:
    first = result.next_actions[0]
    return (first.tool, first.arguments, first.needs_user)


class _MajorOn(NoLateFacts):
    """A MAJOR light-review finding on one version only."""

    def __init__(self, version: str) -> None:
        self.version = version

    def light_reviews(self, version: str) -> LightReviewFacts | None:
        if version != self.version:
            return None
        return LightReviewFacts(findings=LightReviewFindings(items=[LightReviewFinding(severity="major")]))


def _voided_layout(root: Path, monkeypatch: pytest.MonkeyPatch, *, failing: bool = True) -> None:
    """The record at `parts` with layout_freeze's provisional decision DR-013 on v1, and v2 built with its one fast
    check passing. With `failing`, v1's full check failed: a pending VOID that no one recorded."""
    sha = _staged_record(root, carried=("validate", "full") if failing else ("validate",))
    _decide(root, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _at(root, "parts")
    if failing:
        _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])


def _new_version_step(root: Path, flow: LoadedFlow, facts: FactReader | None = None) -> FlowResult:
    return transition(replace(_state(root, flow), facts=facts or NoLateFacts()), to=Stage.parts, version="v2")


@pytest.mark.parametrize("arrival", ["failing full check", "MAJOR light-review finding"])
def test_a_pending_void_is_recorded_at_the_next_allowed_call_before_that_calls_step(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, arrival: str
) -> None:
    failing = arrival == "failing full check"
    _voided_layout(lamp_arm, monkeypatch, failing=failing)
    reader = NoLateFacts() if failing else _MajorOn("v1")
    before = _project(lamp_arm)
    gate = _gates(lamp_arm, intent_flow, reader, "v1")["layout_freeze"]
    assert (gate.state, gate.version, gate.decision) == ("void", "v1", None)

    result = _new_version_step(lamp_arm, intent_flow, reader)

    # The check that made the result wrote nothing: the VOID is DR-014, the call's own provisional step DR-015.
    assert (result.status, result.voided, result.decision_id) == (EnvelopeStatus.ok, ("DR-014",), "DR-015")
    assert result.stage is Stage.parts
    void = _decision(lamp_arm, "DR-014")
    assert (void.status.value, void.gate, void.version, void.supersedes) == (
        "void",
        "layout_freeze",
        "v1",
        ["DR-013"],
    )
    assert void.approval is None
    assert void.evidence_sha256 == EVIDENCE
    step = _decision(lamp_arm, "DR-015")
    assert (step.status.value, step.gate, step.version) == ("provisional", "layout_freeze", "v2")
    # One record transaction: the VOID moves the stage back to layout and the step moves it on to parts again, so
    # product.yaml is left as it was.
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-014-layout-freeze-withdrawn-on-v1.md",
        "design/decisions/DR-015-layout-freeze-provisional-on-v2.md",
        "design/decisions/index.md",
    ]
    assert _gates(lamp_arm, intent_flow, reader, "v1", "v2")["layout_freeze"].state == "provisional"

    again = _new_version_step(lamp_arm, intent_flow, reader)

    # Offering the same result again writes no second VOID.
    assert (again.status, again.voided, again.decision_id) == (EnvelopeStatus.ok, (), "DR-015")
    assert [n for n in _decisions_of(lamp_arm) if "withdrawn" in n] == [
        "DR-014-layout-freeze-withdrawn-on-v1.md"
    ]


def test_pending_void_then_invalid_request(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _voided_layout(lamp_arm, monkeypatch)
    before = _project(lamp_arm)
    product = (lamp_arm / PRODUCT).read_bytes()

    result = transition(_state(lamp_arm, intent_flow), to=Stage.detail, version="v2")

    # An out-of-order request: refused, and no write of its own, the VOID included.
    _refused_with(result, stage="layout")
    assert result.voided == ()
    assert _first_action(result) == ("flow.transition", {"to": "parts", "version": "v2"}, False)
    assert _project(lamp_arm) == before
    assert (lamp_arm / PRODUCT).read_bytes() == product
    assert not [name for name in _decisions_of(lamp_arm) if "withdrawn" in name]
    # A fresh gate-state read already shows the gate void, and the voided stage.
    gate = _gates(lamp_arm, intent_flow, None, "v1")["layout_freeze"]
    assert (gate.state, gate.stage.value) == ("void", "layout")

    allowed = _new_version_step(lamp_arm, intent_flow)

    assert (allowed.status, allowed.voided, allowed.decision_id) == (EnvelopeStatus.ok, ("DR-014",), "DR-015")
    assert [n for n in _decisions_of(lamp_arm) if "withdrawn" in n] == [
        "DR-014-layout-freeze-withdrawn-on-v1.md"
    ]


def test_a_call_the_reopened_state_refuses_writes_no_void_and_names_the_gates_first_step_first(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _voided_layout(lamp_arm, monkeypatch)
    _derived_checks(monkeypatch, ["validate"], ("validate",))
    before = _project(lamp_arm)

    result = _new_version_step(lamp_arm, intent_flow)

    # The provisional step on v2 is refused (its required check is stale), so the VOID waits too. The reopened
    # gate's first step on v2 is that very call, so it is not named: its prerequisite, the check, is.
    _refused_with(result, stage="layout")
    assert [f.code for f in result.findings] == ["approval.provisional_check"]
    assert [(a.tool, a.arguments) for a in result.next_actions] == [
        ("checks.run", {"version": "v2", "check": "validate"}),
    ]
    assert _project(lamp_arm) == before


def _user_void_record(root: Path) -> None:
    """The record at `bom`, built on v1: intent, variant and layout_freeze approved, parts provisional and detail
    approved, all on v1."""
    _at(root, "bom")
    _decide(root, 11, "intent", "approved", version=None, transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _decide(root, 15, "detail", "approved", transition={"from": "detail", "to": "bom"})
    build(root)


def test_a_user_void_with_an_approval_reopens_the_stages_the_void_scope_selects_and_moves_the_stage_back(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _user_void_record(lamp_arm)
    before_gates = _gates(lamp_arm, intent_flow, None, "v1")
    assert {g: before_gates[g].state for g in ("intent", "layout_freeze", "parts", "detail")} == {
        "intent": "approved",
        "layout_freeze": "approved",
        "parts": "provisional",
        "detail": "approved",
    }
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=_approval_request(decision="void"),
    )

    assert (result.status, result.decision_id, result.voided) == (EnvelopeStatus.ok, "DR-016", ())
    assert result.stage is Stage.parts
    assert _stage_of(lamp_arm) == "parts"
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-016-parts-withdrawn-on-v1.md",
        "design/decisions/index.md",
        PRODUCT,
    ]
    void = _decision(lamp_arm, "DR-016")
    assert (void.status.value, void.gate, void.stage.value, void.version, void.supersedes) == (
        "void",
        "parts",
        "parts",
        "v1",
        ["DR-014"],
    )
    assert void.approval is not None
    assert (void.approval.channel.value, void.approval.by) == ("chat", "the owner")
    after = _gates(lamp_arm, intent_flow, None, "v1")
    # parts voids; detail, built on v1, reopens; the earlier stages keep their state.
    assert {g: after[g].state for g in ("intent", "layout_freeze", "parts", "detail")} == {
        "intent": "approved",
        "layout_freeze": "approved",
        "parts": "void",
        "detail": "open",
    }
    assert [n for n in _decisions_of(lamp_arm) if "withdrawn" in n] == ["DR-016-parts-withdrawn-on-v1.md"]


def test_a_user_void_without_an_approval_is_refused_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _user_void_record(lamp_arm)
    before = _project(lamp_arm)

    result = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=TransitionRequest(decision="void"),
    )

    _refused_with(result, stage="bom")
    assert [f.code for f in result.findings] == ["decision.approval_missing"]
    assert _first_action(result) == (
        "flow.transition",
        {"to": "detail", "version": "v1", "decision": "void"},
        True,
    )
    assert _project(lamp_arm) == before


def _unrecordable_layout(root: Path, monkeypatch: pytest.MonkeyPatch, *, design_freeze: bool) -> None:
    """The record at `detail`: layout_freeze's provisional decision DR-013 on v1 holds no evidence digest (the 2.0.0
    shape), so the engine can't record the VOID v1's failed full check forms, and v2 is built with its one fast
    check passing. With `design_freeze`, that single human gate is approved on v1 (DR-014) and reopens with the
    VOID: a failed full check alone doesn't void a single human gate."""
    sha = _staged_record(root, carried=("validate", "full"))
    _decide(
        root,
        13,
        "layout_freeze",
        "provisional",
        evidence_sha256=None,
        transition={"from": "layout", "to": "parts"},
    )
    if design_freeze:
        _decide(
            root,
            14,
            "design_freeze",
            "approved",
            stage="design_freeze",
            transition={"from": "design_freeze", "to": "release"},
        )
    _at(root, "detail")
    _bundle(root, "v1", "full", _packet(_record(root), "fail"), sha)
    _bundle(
        root,
        "v2",
        "validate",
        _packet(_record(root), "pass"),
        build(root, "v2", carried=("validate",)),
        check="validate",
    )
    _derived_checks(monkeypatch, ["validate"])


_HELD = (
    "Ask the user how to go on: gate layout_freeze stays void on v1 and takes no step. The engine can't record the "
    "VOID of DR-013, which holds no evidence digest, and a VOID the user names through flow.transition needs that "
    "digest too. The hold ends once a VOID of DR-013 is on the record or the result that voids v1 no longer "
    "stands. Don't take another step, a wrapper or another tool to get past this gate."
)


def test_a_step_that_would_hide_a_pending_void_the_engine_cant_record_is_refused_and_the_gates_stay_void(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=True)
    gates = _gates(lamp_arm, intent_flow, None, "v1", "v2")
    assert (gates["layout_freeze"].state, gates["design_freeze"].state) == ("void", "open")
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v2")

    # A provisional decision on v2 would replace the void gate, and design_freeze's approval on v1 would count again.
    _refused_with(result, stage="layout")
    assert [(f.code, f.subject) for f in result.findings] == [
        ("flow.transition.void_unrecorded", "layout_freeze")
    ]
    # The finding points to the decision the VOID withdraws, on its front-matter line (FR-041): DR-013 holds no
    # evidence_sha256, so the line is the front matter's first.
    assert [(f.path, f.pointer, f.line) for f in result.findings] == [
        ("design/decisions/DR-013-layout-freeze-provisional.md", "/evidence_sha256", 2)
    ]
    assert result.reason == (
        "gate layout_freeze holds a pending VOID the engine can't record, so it takes no step on any version, "
        "and layout to parts through gate layout_freeze is refused"
    )
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before
    fresh = _gates(lamp_arm, intent_flow, None, "v1", "v2")
    assert (fresh["layout_freeze"].state, fresh["layout_freeze"].version) == ("void", "v1")
    assert fresh["design_freeze"].state == "open"


_HELD_STEPS = {
    "a replacement on v2 that reads void too": (
        "v2",
        TransitionRequest(),
        _MajorOn("v2"),
    ),
    "a clean replacement on v2": ("v2", TransitionRequest(), NoLateFacts()),
    "a replay on v1": ("v1", TransitionRequest(), NoLateFacts()),
    "a VOID the user names on v1": ("v1", _approval_request(decision="void"), NoLateFacts()),
}


@pytest.mark.parametrize("case", list(_HELD_STEPS))
def test_every_step_through_a_gate_whose_pending_void_the_engine_cant_record_is_refused_and_the_void_stays(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    # No downstream approval would count again, so only the gate's identity holds the step: a provisional decision
    # on v2 that reads void too would replace v1's pending VOID with one on v2, and v1's VOID would be gone.
    version, request, reader = _HELD_STEPS[case]
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    before = _project(lamp_arm)

    result = transition(
        replace(_state(lamp_arm, intent_flow), facts=reader), to=Stage.parts, version=version, request=request
    )

    _refused_with(result, stage="layout")
    assert [(f.code, f.subject) for f in result.findings] == [
        ("flow.transition.void_unrecorded", "layout_freeze")
    ]
    assert [(a.tool, a.needs_user, a.reason) for a in result.next_actions] == [("flow.guide", True, _HELD)]
    assert _project(lamp_arm) == before
    fresh = _gates(lamp_arm, intent_flow, reader, "v1", "v2")["layout_freeze"]
    assert (fresh.state, fresh.version, fresh.pending_void) == ("void", "v1", True)


def test_a_refusal_never_recommends_a_step_through_a_gate_whose_pending_void_the_engine_cant_record(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.detail, version="v2")

    # No edge leaves layout for detail; the one that leaves it is layout_freeze's, which takes no step, so the next
    # action asks the user rather than naming it, and the reason names the hold, never the held step.
    _refused_with(result, stage="layout")
    assert result.reason == (
        "no edge leaves layout for detail; a pending VOID the engine can't record holds gate layout_freeze, "
        "so no step goes through it until the hold ends"
    )
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before


def test_an_ambiguous_refusal_names_no_step_through_or_past_a_held_gate(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two edges leave layout: layout_freeze's, which its pending VOID holds, and a plain one to detail. The reason
    # names the plain step and the hold, and never the step through the held gate.
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    two_ways = _with_edge(intent_flow, {"from": "layout", "to": "detail"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, two_ways), version="v2")

    _refused_with(result, stage="layout")
    assert result.reason == (
        "more than one edge leaves layout: layout to detail; name `to`; a pending VOID the engine can't record "
        "holds gate layout_freeze, so no step goes through it until the hold ends"
    )
    # The plain step to detail is no next action either: it skips the held gate, so the transition refuses it.
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before


def test_a_step_past_a_held_gate_names_the_hold_in_its_reason_as_its_action_does(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The plain edge to detail, taken by name, skips layout_freeze, which its pending VOID holds: the reason names
    # the hold, never the held step, as the next action asks the user (bhn-mucwu).
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    two_ways = _with_edge(intent_flow, {"from": "layout", "to": "detail"})
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, two_ways), to=Stage.detail, version="v2")

    _refused_with(result, stage="layout")
    assert result.reason == (
        "the step layout to detail would leave the stage past gate layout_freeze, which a pending VOID the engine "
        "can't record holds, so no step goes through it until the hold ends"
    )
    assert [(a.tool, a.arguments, a.needs_user, a.reason) for a in result.next_actions] == [
        ("flow.guide", None, True, _HELD)
    ]
    assert _project(lamp_arm) == before


def test_an_unrecorded_void_finding_names_no_line_when_the_withdrawn_decisions_file_doesnt_read(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unrecordable_layout(lamp_arm, monkeypatch, design_freeze=False)
    read = transition_checks.read_text

    def unreadable(root: Path, path: str, at: str | None = None) -> str:
        if path.startswith("design/decisions/DR-013"):
            raise RecordReadError(path, "unreadable")
        return read(root, path, at)

    monkeypatch.setattr(transition_checks, "read_text", unreadable)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.parts, version="v2")

    assert [(f.code, f.path, f.pointer, f.line) for f in result.findings] == [
        (
            "flow.transition.void_unrecorded",
            "design/decisions/DR-013-layout-freeze-provisional.md",
            "/evidence_sha256",
            None,
        )
    ]


def _reapproved_on_v2(root: Path) -> None:
    """The record at `detail`: parts approved on v1 (DR-015), then layout_freeze voided on v1 (DR-016), which
    reopens parts, and both gates taken again on v2, parts approved there by DR-019."""
    _at(root, "detail")
    _decide(root, 11, "intent", "approved", version=None, transition={"from": "intent", "to": "specify"})
    _decide(root, 12, "variant", "approved", stage="concept", transition={"from": "concept", "to": "layout"})
    _decide(root, 13, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _decide(root, 14, "parts", "provisional", transition={"from": "parts", "to": "detail"})
    _decide(root, 15, "parts", "approved", transition={"from": "parts", "to": "detail"})
    _decide(
        root, 16, "layout_freeze", "void", supersedes=["DR-013"], transition={"from": "layout", "to": "parts"}
    )
    v2 = {"version": "v2"}
    _decide(root, 17, "layout_freeze", "approved", **v2, transition={"from": "layout", "to": "parts"})
    _decide(root, 18, "parts", "provisional", **v2, transition={"from": "parts", "to": "detail"})
    _decide(root, 19, "parts", "approved", **v2, transition={"from": "parts", "to": "detail"})
    build(root)
    build(root, "v2")


def test_a_user_void_on_an_old_version_is_refused_and_the_new_versions_approval_and_stage_stay(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _reapproved_on_v2(lamp_arm)
    parts = _gates(lamp_arm, intent_flow, None, "v1", "v2")["parts"]
    assert (parts.state, parts.version, parts.decision) == ("approved", "v2", "DR-019")
    before = _project(lamp_arm)

    stale = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=_approval_request(decision="void"),
    )

    # DR-014, parts' provisional decision on v1, is not what the gate rests on, so its VOID is refused.
    _refused_with(stale, stage="detail")
    assert [f.code for f in stale.findings] == ["flow.transition.void_not_active"]
    assert _first_action(stale) == (
        "flow.transition",
        {"to": "detail", "version": "v2", "decision": "void"},
        True,
    )
    assert _project(lamp_arm) == before
    fresh = _gates(lamp_arm, intent_flow, None, "v1", "v2")["parts"]
    assert (fresh.state, fresh.version, fresh.decision) == ("approved", "v2", "DR-019")
    assert _stage_of(lamp_arm) == "detail"

    active = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v2",
        request=_approval_request(decision="void"),
    )

    # The next action, the VOID of the active version, withdraws parts' provisional decision on v2.
    assert (active.status, active.decision_id, active.stage) == (EnvelopeStatus.ok, "DR-020", Stage.parts)
    assert _decision(lamp_arm, "DR-020").supersedes == ["DR-018"]


def test_the_replacement_of_a_void_on_an_old_version_binds_to_the_active_version(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _reapproved_on_v2(lamp_arm)

    stale = transition(
        _state(lamp_arm, intent_flow),
        to=Stage.detail,
        version="v1",
        request=_approval_request(decision="void"),
    )

    assert [a.arguments for a in stale.next_actions] == [
        {"to": "detail", "version": "v2", "decision": "void"}
    ]
    assert stale.bindings == ("v2",)


def test_a_step_is_judged_on_the_record_its_pending_void_leaves_and_both_are_written_in_one_transaction(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # layout_freeze is provisional on v1 with a passing full check, so its human step is due. parts holds a
    # person's scoped approval on v2 (DR-014), and v2's full check failed: a pending VOID that withdraws DR-014, and
    # with it the baseline of every item the approval listed, so the gate view it leaves differs from the one the
    # record on disk gives.
    sha = _staged_record(lamp_arm, carried=("validate", "full"))
    _decide(lamp_arm, 13, "layout_freeze", "provisional", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    scope = item_scope(lamp_arm, _record(lamp_arm)).scope()
    assert scope.items
    v2 = build(lamp_arm, "v2", carried=("full",))
    _decide(
        lamp_arm,
        14,
        "parts",
        "approved",
        version="v2",
        scope=scope.model_dump(mode="json", by_alias=True, exclude_none=True),
        transition={"from": "parts", "to": "detail"},
    )
    _at(lamp_arm, "detail")
    _bundle(lamp_arm, "v2", "full", _packet(_record(lamp_arm), "fail"), v2)
    _derived_checks(monkeypatch, ["validate"], sweep_proved=True)
    assert _gates(lamp_arm, intent_flow, None, "v1", "v2")["parts"].state == "void"
    before = _project(lamp_arm)

    result = _approve(
        _state(lamp_arm, intent_flow), to=Stage.parts, version="v1", request=_approval_request()
    )

    # The view the user approved is the one the VOID leaves; the VOID and the approval land together.
    assert (result.status, result.reason) == (EnvelopeStatus.ok, None)
    assert (result.voided, result.decision_id, result.stage) == (("DR-015",), "DR-016", Stage.parts)
    assert sorted(_written(before, lamp_arm)) == [
        "design/decisions/DR-015-parts-withdrawn-on-v2.md",
        "design/decisions/DR-016-layout-freeze-approved-on-v1.md",
        "design/decisions/index.md",
        PRODUCT,
    ]
    assert _decision(lamp_arm, "DR-015").supersedes == ["DR-014"]
    assert _stage_of(lamp_arm) == "parts"
    fresh = _gates(lamp_arm, intent_flow, None, "v1", "v2")
    assert (fresh["parts"].state, fresh["parts"].decision) == ("void", "DR-015")
    assert fresh["layout_freeze"].approved
